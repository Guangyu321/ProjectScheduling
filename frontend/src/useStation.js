import { computed, onMounted, onUnmounted, shallowRef, ref } from 'vue';
import { bootstrapStation, request } from './api.js';

export function useStation() {
    const bootstrap = shallowRef(null);
    const state = shallowRef(null);
    const history = shallowRef([]);
    const notice = shallowRef(null);
    const connection = ref('连接中');
    const busy = ref(false);
    const ended = computed(() => ['succeeded', 'cancelled', 'empty'].includes(state.value?.state));
    const canCreate = computed(() => connection.value === '已连接' && ended.value && !busy.value && !state.value.locks.length);
    let pending = false;
    let generation = 0;
    let interval;

    function notify(text, error = false) {
        notice.value = { text, error };
    }

    function apply(data) {
        const serviceErrorChanged = data.service_error !== state.value?.service_error || connection.value === '连接中断';
        state.value = data;
        connection.value = data.service_error ? '执行器已停留' : '已连接';
        if (data.service_error && serviceErrorChanged) {
            notify('后台执行已暂停推进：' + data.service_error, true);
        }
    }

    async function refresh() {
        const version = ++generation;
        try {
            const initializing = !bootstrap.value || connection.value === '连接中断';
            const nextBootstrap = initializing ? await bootstrapStation() : null;
            const data = await request('/api/v1/state');
            const config = nextBootstrap ?? bootstrap.value;
            const updatedBootstrap = config?.workcell_revision !== data.workcell_revision ? await bootstrapStation() : nextBootstrap;
            if (version !== generation) return;
            if (updatedBootstrap) bootstrap.value = updatedBootstrap;
            if (initializing && connection.value === '连接中断') notice.value = null;
            apply(data);
            return data;
        } catch (error) {
            if (version !== generation) return;
            if (connection.value !== '连接中断') notify('无法连接工作站：' + error.message, true);
            connection.value = '连接中断';
        }
    }

    async function poll() {
        if (pending || busy.value) return;
        pending = true;
        try { await refresh(); }
        finally { pending = false; }
    }

    async function act(path, body, { success, conflict, failure } = {}) {
        if (busy.value) return;
        busy.value = true;
        generation++;
        try {
            const data = await request(path, body);
            success?.();
            apply(data);
            if (bootstrap.value?.workcell_revision !== data.workcell_revision) await refresh();
            if (!data.service_error) notify('操作已保存，状态已更新。');
        } catch (error) {
            failure?.(error);
            if (error.status === 409) {
                const updated = await refresh();
                if (updated) conflict?.(updated);
                notify((updated ? '状态已变化，已刷新。请核对后再次提交。 ' : '') + error.message, true);
            } else if (error.status === 403) {
                connection.value = '连接中断';
                await refresh();
                notify('控制会话已变化，请核对后再次提交。', true);
            } else {
                notify(error.message, true);
            }
        } finally {
            busy.value = false;
        }
    }

    async function loadHistory() {
        try { history.value = await request('/api/v1/history'); }
        catch (error) { notify(error.message, true); }
    }

    onMounted(() => {
        poll();
        interval = setInterval(poll, 1000);
    });
    onUnmounted(() => {
        clearInterval(interval);
        generation++;
    });
    return { bootstrap, state, history, notice, connection, busy, ended, canCreate, notify, act, loadHistory, refreshDevices: poll };
}
