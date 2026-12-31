<script setup>
import { computed, ref, watch } from 'vue';
import { displayId, deviceLabels, scenarios, stateLabel } from '../utils/labels.js';
import RecordQuery from './RecordQuery.vue';
import ScheduleTable from '../components/ScheduleTable.vue';
import ExecutionTimeline from '../components/ExecutionTimeline.vue';

const props = defineProps({ view: String, state: Object, showRun: Boolean, catalog: Array, previewPanel: Object });
const deviceLabel = computed(() => deviceLabels(props.state?.devices));
const history = ref([]);
const filteredEvents = ref([]);
const selectedRun = ref(null);
const runStates = Object.fromEntries(['running','pausing','paused','blocked','cancelling','cancelled','succeeded','partial']
    .map(state => [state, stateLabel(state)]));
function inspect(row) {
    selectedRun.value = row;
    logTab.value = 'events';
}
const report = computed(() => props.previewPanel?.report);
const overviewTabs = computed(() => {
    const tabs = props.showRun ? [['gantt', '执行甘特图'], ['schedule', '调度状态']] : [];
    if (report.value || !props.showRun) tabs.push(['preview', '排程预览']);
    if (report.value) tabs.push(['simulation', '仿真步骤']);
    return tabs;
});
const overviewTab = ref('gantt');
const showingPreview = computed(() => overviewTab.value === 'preview' || overviewTab.value === 'simulation');
watch([report, () => props.state?.run_id], ([result]) => {
    overviewTab.value = result || !props.showRun ? 'preview' : 'gantt';
}, { immediate: true });
const logTabs = [['history', '批次历史'], ['events', '执行日志']];
const logTab = ref('history');

function focusTab(event, tabs, index) {
    const count = tabs.length;
    const next = (index + count) % count;
    event.currentTarget.parentElement.children[next].focus();
    return tabs[next][0];
}

const eventNames = {
    run_submitted: '批次已提交', operator_submitted: '操作人创建批次', command_intent: '资源预约与命令登记',
    command_accepted: '设备已接受', step_succeeded: '步骤已完成', blocked: '动作结果待核实',
    reconciling: '回执丢失，查询原命令', command_reconciled: '已核实命令状态', run_succeeded: '批次已完成',
    pause_requested: '请求暂停', resume_requested: '请求继续', cancel_requested: '请求取消', alarm_acknowledged: '报警已确认',
    recovery_resolved: '人工核实已记录', recovery_device_verified: '设备已提供完成证据', recovery_started: '启动状态核实',
    operator_recheck: '操作人重新核实', run_pausing: '等待在途动作完成', run_paused: '批次已暂停',
    run_running: '批次继续运行', run_cancelled: '批次已取消', run_cancelling: '等待在途动作核实', run_terminated: '批次已终止',
    run_blocked: '批次等待核实', run_partial: '批次部分完成', scheduling_blocked: '资源或板位阻塞'
};
const events = computed(() => (props.state?.events ?? []).slice(-5).reverse());
const dateFormat = new Intl.DateTimeFormat('zh-CN', {
    year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', second: '2-digit', fractionalSecondDigits: 3, hourCycle: 'h23'
});
const formatTimestamp = timestamp => dateFormat.format(new Date(timestamp));
const plates = computed(() => {
    const slots = new Map(props.state?.locations.map(location => [location.id, location.device_id]));
    return Object.entries(props.state?.positions ?? {}).map(([id, position]) => ({
        id, position,
        owner: slots.get(position) ? deviceLabel.value(slots.get(position)) : '缓冲位置',
        certainty: props.state.certainty[id] === 'known' ? '位置已确认' : '最后已知位置 · 等待核实'
    }));
});
</script>

<template>
    <section v-show="view === 'overview'" class="view" id="view-overview">
        <slot name="controls" />
        <div v-if="showRun || previewPanel?.available" class="card timeline-panel">
            <div class="timeline-toolbar">
                <div class="view-tabs" role="tablist" aria-label="执行视图">
                    <button v-for="([id, label], index) in overviewTabs" :id="'overview-tab-' + id" :key="id" type="button" role="tab"
                        :aria-controls="'view-' + id" :aria-selected="overviewTab === id" :tabindex="overviewTab === id ? 0 : -1"
                        @click="overviewTab = id" @keydown.left.prevent="overviewTab = focusTab($event, overviewTabs, index - 1)"
                        @keydown.right.prevent="overviewTab = focusTab($event, overviewTabs, index + 1)"
                        @keydown.home.prevent="overviewTab = focusTab($event, overviewTabs, 0)"
                        @keydown.end.prevent="overviewTab = focusTab($event, overviewTabs, overviewTabs.length - 1)">{{ label }}</button>
                </div>
                <div v-if="previewPanel?.available" class="preview-actions">
                    <span v-if="showingPreview && report" class="muted">
                        {{ report.summary.plates }} 块 · {{ report.summary.steps }} 步 · 预计 {{ Number(report.summary.duration_s.toFixed(2)) }} 秒
                    </span>
                    <button id="preview-run" type="button" :disabled="previewPanel.previewing || previewPanel.submitting"
                        @click="previewPanel.preview()">
                        {{ previewPanel.previewing ? '正在生成…' : report || previewPanel.previewError ? '重新预览' : '生成预览' }}
                    </button>
                </div>
            </div>
            <p v-if="previewPanel?.previewError" class="notice error" role="alert">{{ previewPanel.previewError }}</p>
            <section v-if="showRun" v-show="overviewTab === 'gantt'" id="view-gantt" role="tabpanel" aria-labelledby="overview-tab-gantt">
                <ExecutionTimeline v-if="!showingPreview" :state="state" />
            </section>
            <section v-if="showRun" v-show="overviewTab === 'schedule'" id="view-schedule" role="tabpanel" aria-labelledby="overview-tab-schedule">
                <p class="muted">“可派发”表示满足当前条件，资源以实际预约结果为准。</p>
                <ScheduleTable v-if="overviewTab === 'schedule'" :state="state" :catalog="catalog" />
            </section>
            <section v-if="report || !showRun" v-show="overviewTab === 'preview'" class="batch-preview" id="view-preview"
                role="tabpanel" aria-labelledby="overview-tab-preview">
                <ExecutionTimeline v-if="report && showingPreview" :report="report" :devices="state.devices" />
            </section>
            <section v-if="report" v-show="overviewTab === 'simulation'" id="view-simulation"
                role="tabpanel" aria-labelledby="overview-tab-simulation">
                <ScheduleTable v-if="overviewTab === 'simulation'" :report="report" :devices="state.devices" :catalog="catalog" />
            </section>
        </div>
        <div v-show="showRun" class="two-col">
            <div class="card"><h2>当前板位</h2><div id="plates-summary">
                <div v-for="plate in plates" :key="plate.id" class="plate-card">
                    <div><span class="plate-id">{{ plate.id }}</span><small>{{ plate.certainty }}</small></div>
                    <div class="plate-location">{{ plate.position }}<small>{{ plate.owner }}</small></div>
                </div>
                <div v-if="!plates.length" class="empty">尚未装载样品板</div>
            </div></div>
            <div class="card"><h2>最近事件</h2><div id="recent-events">
                <div v-for="event in events" :key="event.seq" class="event">
                    <span>{{ event.sim_time }}s</span><div>{{ eventNames[event.kind] || event.kind }}<small>{{ event.subject }}</small></div>
                </div>
                <div v-if="!events.length" class="empty">执行后显示审计记录</div>
            </div></div>
        </div>
    </section>

    <section v-show="view === 'devices'" class="view" id="view-devices">
        <slot name="device-management" />
        <div class="card"><h2>板位与身份</h2><p class="muted">未确认时显示最后已知位置，相关资源持续保留。</p>
            <div id="plates-detail">
                <div v-for="plate in plates" :key="plate.id" class="plate-card">
                    <div><span class="plate-id">{{ plate.id }}</span><small>{{ plate.certainty }}</small></div>
                    <div class="plate-location">{{ plate.position }}<small>{{ plate.owner }}</small></div>
                </div>
                <div v-if="!plates.length" class="empty">尚未装载样品板</div>
            </div>
        </div>
    </section>

    <section v-show="view === 'logs'" class="view" id="view-logs">
        <div class="view-tabs" role="tablist" aria-label="日志视图">
            <button v-for="([id, label], index) in logTabs" :id="'log-tab-' + id" :key="id" type="button" role="tab"
                :aria-controls="'view-' + id" :aria-selected="logTab === id" :tabindex="logTab === id ? 0 : -1"
                @click="logTab = id" @keydown.left.prevent="logTab = focusTab($event, logTabs, index - 1)"
                @keydown.right.prevent="logTab = focusTab($event, logTabs, index + 1)"
                @keydown.home.prevent="logTab = focusTab($event, logTabs, 0)"
                @keydown.end.prevent="logTab = focusTab($event, logTabs, logTabs.length - 1)">{{ label }}</button>
        </div>

        <section v-show="logTab === 'history'" id="view-history" class="card" role="tabpanel" aria-labelledby="log-tab-history">
            <h2>批次历史</h2>
            <RecordQuery endpoint="history" :active="view === 'logs' && logTab === 'history'"
                :states="runStates" placeholder="批次、流程名称或场景" refresh-id="refresh-history"
                :refresh-key="state?.run_id + state?.state" @rows="history = $event" />
            <div class="table-scroll"><table>
                <thead><tr><th>批次</th><th>创建时间</th><th>流程 / 场景</th><th>状态</th><th>完成步骤</th><th>虚拟时间</th></tr></thead>
                <tbody id="history-rows">
                    <tr v-for="row in history" :key="row.run_id">
                        <td><button type="button" :title="row.run_id" @click="inspect(row)">{{ displayId(row.run_id) }} · 日志</button></td><td>{{ new Date(row.created_at).toLocaleString() }}</td>
                        <td>{{ row.workflow_name || '标准双板实验' }}{{ row.workflow_version ? ' · v' + row.workflow_version : '' }}<br><small class="muted">{{ scenarios[row.scenario] }}</small></td>
                        <td>{{ stateLabel(row.state) || '已创建' }}</td><td>{{ row.completed ?? 0 }} / {{ row.total ?? 0 }}</td><td>{{ row.sim_time ?? 0 }}s</td>
                    </tr>
                    <tr v-if="!history.length"><td colspan="6" class="empty">还没有运行历史</td></tr>
                </tbody>
            </table></div>
        </section>

        <section v-show="logTab === 'events'" id="view-events" class="card" role="tabpanel" aria-labelledby="log-tab-events">
            <h2>执行审计日志</h2>
            <RecordQuery endpoint="events" :active="view === 'logs' && logTab === 'events'" :kinds="eventNames"
                :run-id="selectedRun?.run_id" :run-created-at="selectedRun?.created_at" :refresh-key="state?.run_id + '-' + state?.events.length"
                placeholder="批次、步骤或操作人" @rows="filteredEvents = $event" @clear-run="selectedRun = null" />
            <div class="table-scroll"><table>
                <thead><tr><th>批次</th><th>时间</th><th>序号</th><th>虚拟时间</th><th>事件</th><th>对象</th><th>详情</th></tr></thead>
                <tbody id="event-rows">
                    <tr v-for="event in filteredEvents" :key="event.run_id + event.seq"><td :title="event.run_id">{{ displayId(event.run_id) }}</td>
                        <td>{{ formatTimestamp(event.utc) }}</td><td>{{ event.seq }}</td><td>{{ event.sim_time }}s</td>
                        <td>{{ eventNames[event.kind] || event.kind }}</td><td>{{ event.subject }}</td><td class="details">{{ JSON.stringify(event.body) }}</td></tr>
                    <tr v-if="!filteredEvents.length"><td colspan="7" class="empty">没有匹配的记录</td></tr>
                </tbody>
            </table></div>
        </section>
    </section>
</template>

<style scoped>
#view-events .card-title { flex-wrap: wrap; }
.view-tabs { display: flex; gap: 6px; flex-wrap: wrap; padding-bottom: 9px; margin-bottom: 10px; border-bottom: 1px solid var(--line); }
.view-tabs button { padding: 5px 10px; border-color: transparent; background: transparent; color: var(--muted); font-size: 13px; }
.view-tabs button[aria-selected='true'] { background: #e6f2f4; color: #096c76; font-weight: 650; }
.timeline-toolbar, .preview-actions { display:flex; align-items:center; flex-wrap:wrap; gap:8px 14px; }
.timeline-toolbar { justify-content:space-between; padding-bottom:9px; margin-bottom:10px; border-bottom:1px solid var(--line); }
.timeline-toolbar .view-tabs { padding:0; margin:0; border:0; }
.preview-actions { margin-left:auto; justify-content:flex-end; }
#preview-run { font-size:13px; padding:6px 13px; }
</style>
