<script setup>
import { ref, watch } from 'vue';
import { fetchRecords } from '../api/batches.js';
import { displayId } from '../utils/labels.js';

const props = defineProps({
    endpoint: String, active: Boolean, refreshKey: String, placeholder: String,
    states: Object, kinds: Object, runId: String, runCreatedAt: String, refreshId: String
});
const emit = defineEmits(['rows', 'clear-run']);
const q = ref('');
const status = ref('');
const start = ref('');
const end = ref('');
const error = ref('');
const loading = ref(false);
const page = ref(0);
const more = ref(false);
const size = 50;
let generation = 0;
let applied = {};
let rollingWeek = true;
let editingDates = false;

function localMinute(date) {
    const local = new Date(date.getTime() - date.getTimezoneOffset() * 60000);
    return local.toISOString().slice(0, 16);
}

function updateWeek() {
    const now = new Date();
    const from = new Date(now);
    from.setDate(now.getDate() - 7);
    // A selected historical batch can predate the default window.
    if (props.runCreatedAt && Date.parse(props.runCreatedAt) < from.getTime()) {
        from.setTime(Date.parse(props.runCreatedAt));
        from.setHours(0, 0, 0, 0);
    }
    if (!editingDates) {
        start.value = localMinute(from);
        end.value = localMinute(now);
    }
    // The API excludes the end instant. Keep seconds so fresh alarms are visible.
    applied.start = from.toISOString();
    applied.end = now.toISOString();
}

async function load(index = 0, apply = false) {
    const current = ++generation;
    error.value = '';
    if (apply) {
        if (editingDates && start.value && end.value && start.value >= end.value) {
            error.value = '结束时间须晚于开始时间';
            loading.value = false;
            return;
        }
        if (editingDates) rollingWeek = false;
        editingDates = false;
        applied = { q: q.value.trim(), [props.kinds ? 'kind' : 'state']: status.value };
        if (start.value) applied.start = new Date(start.value).toISOString();
        if (end.value) applied.end = new Date(end.value).toISOString();
    }
    if (rollingWeek) updateWeek();
    const params = new URLSearchParams({ ...applied, limit: size + 1, offset: index * size });
    if (props.runId) params.set('run_id', props.runId);
    loading.value = true;
    try {
        const rows = await fetchRecords(props.endpoint, params);
        if (current !== generation) return;
        more.value = rows.length > size;
        page.value = index;
        emit('rows', rows.slice(0, size));
    } catch (e) {
        if (current === generation) error.value = e.message;
    } finally {
        if (current === generation) loading.value = false;
    }
}

function resetFilters() {
    q.value = status.value = '';
    applied = {};
    editingDates = false;
    rollingWeek = true;
}

function reset() {
    if (props.runId) {
        emit('clear-run');
        return;
    }
    resetFilters();
    load();
}

watch(() => [props.active, props.runId, props.refreshKey], ([active, run], old) => {
    if (!active) return;
    if (old && run !== old[1]) {
        resetFilters();
        emit('rows', []);
    }
    load(old?.[1] === run ? page.value : 0);
}, { immediate: true });
</script>

<template>
    <form class="record-filters" @submit.prevent="load(0, true)">
        <div class="criteria">
            <input type="search" :placeholder="placeholder" :aria-label="placeholder" v-model="q" maxlength="160">
            <select v-model="status" aria-label="筛选记录">
                <option value="">{{ kinds ? '全部事件' : '全部状态' }}</option>
                <option v-for="(name, key) in kinds || states" :key="key" :value="key">{{ name }}</option>
            </select>
        </div>
        <div class="time-range">
            <label class="time-field"><span>从</span>
                <input type="datetime-local" v-model="start" @input="editingDates = true">
            </label>
            <label class="time-field"><span>至</span>
                <input type="datetime-local" v-model="end" @input="editingDates = true">
            </label>
        </div>
        <div class="query-buttons">
            <button class="primary" type="submit">查询</button>
            <button type="button" @click="reset">重置</button>
            <button type="button" :id="refreshId" @click="load(page)">刷新</button>
        </div>
        <span v-if="runId">批次 {{ displayId(runId) }} <button type="button" @click="reset">全部批次</button></span>
        <div class="pager">
            <button type="button" :disabled="loading || !page" @click="load(page - 1)">上一页</button>
            <span>第 {{ page + 1 }} 页</span>
            <button type="button" :disabled="loading || !more" @click="load(page + 1)">下一页</button>
        </div>
        <span v-if="error" role="alert">{{ error }}</span>
    </form>
</template>

<style scoped>
.record-filters, .criteria, .time-range, .time-field, .query-buttons, .pager {
    display:flex;
    align-items:center;
    gap:8px;
}
.record-filters {
    container-type:inline-size;
    flex-wrap:wrap;
    margin:12px 0;
    font-size:13px;
    color:var(--muted);
}
.criteria {
    flex:1 1 280px;
    max-width:max(280px, calc(50% - 237px));
    min-width:0;
}
.criteria input { flex:1; min-width:0; }
.criteria select { width:40%; max-width:185px; }
.time-range { flex-wrap:wrap; max-width:100%; }
.time-field { margin:0; max-width:100%; font:inherit; }
.time-field input { width:205px; min-width:0; }
.query-buttons, .pager { white-space:nowrap; }
.pager { margin-left:auto; }
input, select, button { height:36px; max-width:100%; font-size:13px; padding:6px 8px; }
[role=alert] { flex-basis:100%; color:#b42318; }

@container (max-width: 1100px) {
    .time-field input { width:182px; }
    .criteria { flex-basis:260px; max-width:max(260px, calc(50% - 214px)); }
    .pager, .query-buttons { gap:5px; }
}
@container (max-width: 835px) {
    .criteria { flex-basis:100%; max-width:100%; }
    .time-range { flex:1 1 420px; }
    .time-field { flex:1 1 204px; }
    .time-field input { flex:1; }
}
</style>
