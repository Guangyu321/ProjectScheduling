import { computed, onMounted, onUnmounted, shallowRef, ref } from 'vue';
import { bootstrapStation, request, stationSocketUrl } from '../api/client.js';

function stateCursor(previous) {
    const params = new URLSearchParams({ after_seq: previous?.events.at(-1)?.seq ?? 0 });
    if (previous?.run_id) params.set('run_id', previous.run_id);
    if (previous?.state_revision) params.set('since', previous.state_revision);
    return '?' + params;
}

export function statePath(previous) {
    return '/api/v1/state' + stateCursor(previous);
}

export function mergeState(previous, data) {
    if (data.unchanged) return previous;
    if (data.events_reset !== false || !previous || previous.run_id !== data.run_id) return data;
    return { ...data, events: data.events.length ? previous.events.concat(data.events) : previous.events };
}

const terminal = new Set(['succeeded', 'partial', 'cancelled', 'empty']);

export function admission(state) {
    if (!state || state.service_error || state.snapshot_stale) return null;
    const group = state.batch_group ?? [];
    const active = group.some(batch => !terminal.has(batch.state));
    if (!active) return terminal.has(state.state) && !state.locks.length ? 'single' : null;
    if (group.length >= state.group_limit || group.some(batch => batch.state === 'blocked')) return null;
    return 'parallel';
}

export function useStation() {
    const bootstrap = shallowRef(null);
    const state = shallowRef(null);
    const notice = shallowRef(null);
    const connection = ref('连接中');
    const transport = ref('http');
    const busy = ref(false);
    const ended = computed(() => ['succeeded', 'partial', 'cancelled', 'empty'].includes(state.value?.state));
    const admissionMode = computed(() => admission(state.value));
    const canCreate = computed(() => connection.value === '已连接' && !busy.value && !!admissionMode.value);
    let pending = false;
    let generation = 0;
    let interval;
    let socket;
    let watchdog;
    let retryAt = 0;
    let retryDelay = 1000;
    let stopped = false;

    function notify(text, error = false, requestId) {
        notice.value = { text, error, requestId };
    }

    function apply(data) {
        const serviceErrorChanged = data.service_error !== state.value?.service_error || connection.value === '连接中断';
        state.value = data;
        connection.value = data.service_error ? '执行器已停留' : '已连接';
        if (data.service_error && serviceErrorChanged) {
            notify('后台执行已暂停推进：' + data.service_error, true);
        }
    }

    async function refresh(reset = false) {
        const version = ++generation;
        try {
            const initializing = reset || !bootstrap.value || connection.value === '连接中断';
            const nextBootstrap = initializing ? await bootstrapStation() : null;
            const previous = initializing ? null : state.value;
            const data = mergeState(previous, await request(statePath(previous)));
            if (version !== generation) return;
            if (data === previous) return data;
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

    function disconnect() {
        clearTimeout(watchdog);
        transport.value = 'http';
        const previous = socket;
        socket = null;
        previous?.close();
    }

    function backoff() {
        retryAt = Date.now() + retryDelay;
        retryDelay = Math.min(retryDelay * 2, 30000);
    }

    async function subscribe(version) {
        const url = await stationSocketUrl(stateCursor(state.value));
        if (version !== generation || stopped) return;
        const stream = new WebSocket(url);
        socket = stream;
        function lost() {
            if (stream !== socket) return;
            disconnect();
            backoff();
            poll();
        }
        watchdog = setTimeout(lost, 5000);
        stream.onclose = stream.onerror = lost;
        stream.onmessage = event => {
            if (stream !== socket) return;
            let frame;
            try { frame = JSON.parse(event.data); }
            catch { return lost(); }
            if (!frame?.server_instance || !['heartbeat', 'station.updated'].includes(frame.type)) return lost();
            if (frame.server_instance !== bootstrap.value.server_instance) {
                disconnect();
                return poll(true);
            }
            if (frame.type === 'station.updated') {
                const data = frame.data;
                if (!data?.state_revision || !Array.isArray(data.events)) return lost();
                if (data.workcell_revision !== bootstrap.value.workcell_revision) {
                    disconnect();
                    return poll(true);
                }
                apply(mergeState(state.value, data));
            }
            transport.value = 'websocket';
            retryDelay = 1000;
            clearTimeout(watchdog);
            watchdog = setTimeout(lost, 30000);
        };
    }

    async function poll(reset = false) {
        if (stopped || socket || pending || busy.value) return;
        pending = true;
        try {
            const data = await refresh(reset);
            if (data && !stopped && !busy.value && Date.now() >= retryAt) {
                try { await subscribe(generation); }
                catch { backoff(); }
            }
        }
        finally { pending = false; }
    }

    function refreshDevices() {
        disconnect();
        return poll();
    }

    async function act(path, body, { success, conflict, failure } = {}) {
        if (busy.value) return;
        busy.value = true;
        // A POST returns a full snapshot. Never merge deltas from its previous cursor.
        disconnect();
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
                notify(error.message, true, error.requestId);
            }
        } finally {
            busy.value = false;
            poll();
        }
    }

    onMounted(() => {
        poll();
        interval = setInterval(poll, 1000);
    });
    onUnmounted(() => {
        stopped = true;
        disconnect();
        clearInterval(interval);
        generation++;
    });
    return { bootstrap, state, notice, connection, transport, busy, ended, canCreate, admissionMode, notify, act, refreshDevices };
}
