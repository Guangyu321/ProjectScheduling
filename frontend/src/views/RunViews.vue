<script setup>
import { computed, ref } from 'vue';
import { deviceLabels, scenarios, stateLabel } from '../utils/labels.js';
import RecordQuery from './RecordQuery.vue';
import ExecutionTimeline from '../components/ExecutionTimeline.vue';

const props = defineProps({ view: String, state: Object });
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
const overviewTabs = [['gantt', '执行甘特图'], ['schedule', '调度状态']];
const overviewTab = ref('gantt');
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
const waitReasons = {
    dependencies: '等待前置步骤', devices: '设备未就绪', resources: '等待资源释放',
    gripper_occupied: '机械臂夹具占用', position_unknown: '板位待核实', source_position: '样品板未到源板位',
    stack_queue: '等待堆栈前一块板出板',
    target_occupied: '目标板位占用', run_paused: '批次已暂停', run_pausing: '批次暂停中',
    run_blocked: '批次等待核实', run_cancelling: '批次取消中', run_error: '执行服务已停留'
};
const events = computed(() => (props.state?.events ?? []).slice(-5).reverse());
const scheduleRows = computed(() => {
    const timestampsByStep = new Map();
    for (const event of props.state?.events ?? []) {
        if (event.kind === 'command_intent') {
            timestampsByStep.set(event.subject, { dispatched: event.utc });
        } else if (event.kind === 'step_succeeded') {
            timestampsByStep.set(event.subject, { ...timestampsByStep.get(event.subject), completed: event.utc });
        }
    }
    return (props.state?.schedule ?? []).map(entry => ({ ...entry, timestamps: timestampsByStep.get(entry.id) }));
});
const dateFormat = new Intl.DateTimeFormat('zh-CN', {
    year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', second: '2-digit', fractionalSecondDigits: 3, hourCycle: 'h23'
});
const formatTimestamp = timestamp => dateFormat.format(new Date(timestamp));
const steps = computed(() => new Map(props.state?.workflow?.steps.map(step => [step.id, step])));
const plates = computed(() => {
    const slots = new Map(props.state?.locations.map(location => [location.id, location.device_id]));
    return Object.entries(props.state?.positions ?? {}).map(([id, position]) => ({
        id, position,
        owner: slots.get(position) ? deviceLabel.value(slots.get(position)) : '缓冲位置',
        certainty: props.state.certainty[id] === 'known' ? '位置已确认' : '最后已知位置 · 等待核实'
    }));
});
function waitingFor(entry) {
    return entry.waiting_for.map(id => entry.reason === 'devices' ? deviceLabel.value(id) : id).join('、');
}
</script>

<template>
    <section v-show="view === 'overview'" class="view" id="view-overview">
        <slot name="controls" />
        <div class="card">
            <div class="view-tabs" role="tablist" aria-label="执行视图">
                <button v-for="([id, label], index) in overviewTabs" :id="'overview-tab-' + id" :key="id" type="button" role="tab"
                    :aria-controls="'view-' + id" :aria-selected="overviewTab === id" :tabindex="overviewTab === id ? 0 : -1"
                    @click="overviewTab = id" @keydown.left.prevent="overviewTab = focusTab($event, overviewTabs, index - 1)"
                    @keydown.right.prevent="overviewTab = focusTab($event, overviewTabs, index + 1)"
                    @keydown.home.prevent="overviewTab = focusTab($event, overviewTabs, 0)"
                    @keydown.end.prevent="overviewTab = focusTab($event, overviewTabs, overviewTabs.length - 1)">{{ label }}</button>
            </div>
            <section v-show="overviewTab === 'gantt'" id="view-gantt" role="tabpanel" aria-labelledby="overview-tab-gantt">
                <ExecutionTimeline :state="state" />
            </section>
            <section v-show="overviewTab === 'schedule'" id="view-schedule" role="tabpanel" aria-labelledby="overview-tab-schedule">
                <p class="muted">“可派发”表示满足当前条件，资源以实际预约结果为准。</p>
                <div class="table-scroll overview-schedule-scroll" tabindex="0" role="region" aria-label="步骤调度表">
                    <table>
                        <thead><tr>
                            <th>步骤</th><th title="操作台本地派发时间">开始时间</th><th title="操作台本地完成时间">完成时间</th>
                            <th>样品板</th><th>设备</th><th>状态</th><th>等待原因</th>
                        </tr></thead>
                        <tbody id="schedule-rows">
                            <tr v-for="entry in scheduleRows" :key="entry.id">
                                <td><code>{{ entry.id }}</code></td>
                                <td class="schedule-timestamp">
                                    <time v-if="entry.timestamps?.dispatched" :datetime="entry.timestamps.dispatched">{{ formatTimestamp(entry.timestamps.dispatched) }}</time>
                                    <span v-else class="muted" aria-label="暂无开始时间">—</span>
                                </td>
                                <td class="schedule-timestamp">
                                    <time v-if="entry.timestamps?.completed" :datetime="entry.timestamps.completed">{{ formatTimestamp(entry.timestamps.completed) }}</time>
                                    <span v-else class="muted" aria-label="暂无完成时间">—</span>
                                </td>
                                <td>{{ steps.get(entry.id)?.plate_id }}</td>
                                <td>{{ deviceLabel(steps.get(entry.id)?.device_id) }}</td><td>{{ stateLabel(entry.status) }}</td>
                                <td>{{ waitReasons[entry.reason] }}<template v-if="entry.waiting_for.length"><br><small>{{ waitingFor(entry) }}</small></template></td>
                            </tr>
                            <tr v-if="!scheduleRows.length"><td colspan="7" class="empty">尚无排程步骤</td></tr>
                        </tbody>
                    </table>
                </div>
            </section>
        </div>
        <div class="two-col">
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
                        <td><button type="button" :title="row.run_id" @click="inspect(row)">{{ row.run_id.slice(0, 8) }} · 日志</button></td><td>{{ new Date(row.created_at).toLocaleString() }}</td>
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
                    <tr v-for="event in filteredEvents" :key="event.run_id + event.seq"><td :title="event.run_id">{{ event.run_id.slice(0, 8) }}</td>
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
.overview-schedule-scroll { max-height: min(62dvh, 560px); }
.overview-schedule-scroll thead th { position: sticky; top: 0; z-index: 1; }
.schedule-timestamp { font-variant-numeric: tabular-nums; }
</style>
