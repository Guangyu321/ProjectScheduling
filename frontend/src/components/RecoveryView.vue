<script setup>
import { computed, ref, shallowRef, watch } from 'vue';
import { request } from '../api.js';
import { deviceLabels } from '../labels.js';

const props = defineProps({ active: Boolean, state: Object, notice: Object, actor: Function, act: Function, notify: Function, busy: Boolean });
const dialog = ref(null);
const selected = shallowRef(null);
const form = ref({});
const submitted = ref(false);
const tabs = [['live', '实时报警'], ['history', '历史记录']];
const tab = ref('live');
const tabList = ref(null);
const archived = shallowRef([]);
const loadingHistory = ref(false);
const historyError = ref('');
let historyRequest = 0;
const deviceLabel = computed(() => deviceLabels(props.state?.devices));
const timeFormat = new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit'
});
const formatTime = value => value ? timeFormat.format(new Date(value)) : '—';
const newestFirst = (left, right) => (right.occurred_at || '').localeCompare(left.occurred_at || '');
const alarms = computed(() => {
    const commands = new Map(props.state?.commands.map(command => [command.id, command]));
    const recoveries = new Map(props.state?.recoveries.map(item => [item.command_id, item]));
    const steps = new Map(props.state?.workflow?.steps.map(step => [step.id, step]));
    const occurred = new Map(props.state?.events.filter(event => event.kind === 'blocked')
        .map(event => [event.body.command_id, event.utc]));
    return (props.state?.alarms ?? []).map(alarm => {
        const command = commands.get(alarm.command_id);
        return {
            ...alarm, command, step_id: command?.step_id, device_id: steps.get(command?.step_id)?.device_id,
            recovery: recoveries.get(alarm.command_id), run_id: props.state.run_id, occurred_at: occurred.get(alarm.command_id)
        };
    });
});
const liveAlarms = computed(() => alarms.value.filter(alarm => alarm.state !== 'resolved').sort(newestFirst));
const alarmHistory = computed(() => [
    ...archived.value.filter(alarm => alarm.run_id !== props.state?.run_id),
    ...alarms.value.filter(alarm => alarm.state === 'resolved')
].sort(newestFirst));
const expectedLocation = computed(() => {
    const step = selected.value?.step;
    if (!step) return '';
    if (step.kind !== 'transport') return step.location;
    return form.value.decision === 'completed' ? step.target : step.source;
});
const needsBarcode = computed(() => form.value.decision === 'completed' && selected.value?.step.capability === 'identity.scan');
const needsResult = computed(() => form.value.decision === 'completed' && selected.value?.step.capability === 'fluorescence.measure');

async function loadHistory() {
    const generation = ++historyRequest;
    loadingHistory.value = true;
    historyError.value = '';
    try {
        const records = await request('/api/v1/alarms/history');
        if (generation === historyRequest) archived.value = records;
    } catch (error) {
        if (generation === historyRequest) historyError.value = error.message;
    } finally {
        if (generation === historyRequest) loadingHistory.value = false;
    }
}

watch(() => props.active && tab.value === 'history' ? props.state?.run_id ?? '' : null, runId => {
    if (runId !== null) loadHistory();
});

function focusTab(index) {
    const next = (index + tabs.length) % tabs.length;
    tab.value = tabs[next][0];
    tabList.value.children[next].focus();
}

function open(command) {
    const step = props.state.workflow.steps.find(item => item.id === command.step_id);
    selected.value = { commandId: command.id, step, runId: props.state.run_id, version: props.state.version };
    form.value = { decision: 'completed', plate: '', location: '', barcode: '', result: '', reason: '', observation: '', stopped: false };
    submitted.value = false;
    dialog.value.showModal();
}

function acknowledge(commandId) {
    try {
        props.act(`/api/v1/alarms/${commandId}/acknowledge`, { actor: props.actor(), expected_version: props.state.version });
    } catch (error) { props.notify(error.message, true); }
}

function resolve() {
    submitted.value = true;
    const fields = form.value;
    const target = selected.value;
    try {
        const evidence = { plate_id: fields.plate.trim(), location: fields.location.trim(), device_stopped: fields.stopped, observation: fields.observation };
        if (needsBarcode.value) evidence.barcode = fields.barcode.trim();
        if (needsResult.value) evidence.result = JSON.parse(fields.result);
        props.act(`/api/v1/recoveries/${target.commandId}/resolve`, {
            decision: fields.decision, actor: props.actor(), reason: fields.reason, evidence, expected_version: target.version
        }, {
            success: () => dialog.value.close(),
            conflict: state => {
                if (state.run_id === target.runId) target.version = state.version;
            }
        });
    } catch (error) { props.notify(error.message, true); }
}
</script>

<template>
    <section class="view" id="view-recovery">
        <div class="card alarm-center">
            <div ref="tabList" class="alarm-tabs" role="tablist" aria-label="报警视图">
                <button v-for="([id, label], index) in tabs" :id="'alarm-tab-' + id" :key="id" type="button" role="tab"
                    :aria-controls="'alarm-panel-' + id" :aria-selected="tab === id" :tabindex="tab === id ? 0 : -1"
                    @click="tab = id" @keydown.left.prevent="focusTab(index - 1)" @keydown.right.prevent="focusTab(index + 1)"
                    @keydown.home.prevent="focusTab(0)" @keydown.end.prevent="focusTab(tabs.length - 1)">{{ label }}</button>
            </div>
            <div v-for="[id, label] in tabs" v-show="tab === id" :id="'alarm-panel-' + id" :key="id"
                role="tabpanel" :aria-labelledby="'alarm-tab-' + id">
                <div v-if="id === 'history'" class="alarm-history-controls">
                    <p v-if="historyError" role="alert" class="muted">无法读取历史报警：{{ historyError }}</p>
                    <button type="button" :disabled="loadingHistory" @click="loadHistory">刷新历史记录</button>
                </div>
                <p v-else-if="liveAlarms.length" class="muted">确认报警后，仍需核实设备状态才能解除阻塞。</p>
                <div class="table-scroll" tabindex="0" role="region" :aria-label="label + '表格'">
                    <table :aria-busy="id === 'history' && loadingHistory">
                        <thead><tr><th>序号</th><th>报警设备</th><th>报警内容</th><th>报警详情</th><th>优先级</th><th>时间</th>
                            <th>{{ id === 'live' ? '操作' : '状态' }}</th></tr></thead>
                        <tbody>
                            <tr v-for="(alarm, index) in (id === 'live' ? liveAlarms : alarmHistory)" :key="alarm.command_id">
                                <td>{{ index + 1 }}</td><td>{{ deviceLabel(alarm.device_id) || '—' }}</td>
                                <td class="alarm-detail">{{ alarm.reason }}</td>
                                <td class="alarm-detail"><div>步骤 {{ alarm.step_id || '—' }}</div>
                                    <small class="muted">批次 {{ alarm.run_id?.slice(0, 8) }} · 命令 {{ alarm.command_id.slice(0, 8) }}</small>
                                    <div v-if="alarm.recovery?.actor" class="muted">核实人 {{ alarm.recovery.actor }} · {{ alarm.recovery.reason }}</div>
                                </td>
                                <td><span class="badge warn alarm-priority">高</span></td>
                                <td><time v-if="alarm.occurred_at" :datetime="alarm.occurred_at">{{ formatTime(alarm.occurred_at) }}</time><span v-else>—</span></td>
                                <td v-if="id === 'live'">
                                    <div class="actions">
                                        <button type="button" :data-ack="alarm.command_id" :disabled="busy || alarm.state === 'acknowledged'"
                                            @click="acknowledge(alarm.command_id)">{{ alarm.state === 'acknowledged' ? '已确认' : '确认报警' }}</button>
                                        <button type="button" :data-resolve="alarm.command_id" class="primary" :disabled="busy || !alarm.command"
                                            @click="open(alarm.command)">提交核实证据</button>
                                    </div>
                                </td>
                                <td v-else>{{ alarm.state === 'resolved' ? '已解决' : alarm.state === 'acknowledged' ? '已确认 · 未解决' : '未解决' }}</td>
                            </tr>
                            <tr v-if="id === 'live' ? !liveAlarms.length : !alarmHistory.length">
                                <td colspan="7" class="empty alarm-empty">{{ id === 'live' ? '当前没有待处理报警。' : (loadingHistory ? '正在读取历史报警…' : '暂无历史报警。') }}</td>
                            </tr>
                        </tbody>
                    </table>
                </div>
            </div>
        </div>
        <dialog id="resolve-dialog" ref="dialog">
            <form id="resolve-form" @submit.prevent="resolve">
                <p v-if="submitted && notice?.error" class="form-error notice error">{{ notice.text }}</p>
                <h2>提交核实证据</h2><p id="resolve-context" class="muted">步骤 {{ selected?.step.id }} · 板 {{ selected?.step.plate_id }}</p>
                <label>核实结论<select id="decision" v-model="form.decision">
                    <option value="completed">确认动作已完成</option><option value="not_started">确认未执行，允许新命令重试</option>
                </select></label>
                <p id="expected-location" class="form-note">此结论需要核实的位置为 {{ expectedLocation }}。请填写实际观察到的板 ID 与位置。</p>
                <div class="form-grid">
                    <label>观察到的板 ID<input id="observed-plate" v-model="form.plate" required></label>
                    <label>观察到的位置<input id="observed-location" v-model="form.location" required></label>
                </div>
                <label v-if="needsBarcode" id="barcode-field">实际条码<input id="observed-barcode" v-model="form.barcode"></label>
                <label v-if="needsResult" id="result-field">测量结果 JSON<textarea id="observed-result" v-model="form.result"></textarea></label>
                <label>核实理由<textarea id="resolve-reason" v-model="form.reason" required maxlength="2000"></textarea></label>
                <label>现场观察记录<textarea id="observation" v-model="form.observation" required maxlength="4000"></textarea></label>
                <label class="check"><input id="device-stopped" v-model="form.stopped" type="checkbox" required>已核实设备动作停止，可以进行状态核对</label>
                <p class="form-note">核实后需点击“继续运行”。已取消的批次会保留取消状态。</p>
                <div class="dialog-actions"><button type="button" @click="dialog.close()">返回</button>
                    <button type="submit" class="primary" :disabled="busy">保存证据并核实</button></div>
            </form>
        </dialog>
    </section>
</template>

<style scoped>
.alarm-tabs { display: flex; gap: 12px; margin-bottom: 12px; border-bottom: 1px solid var(--line); }
.alarm-tabs button { background: transparent; border: 0; border-bottom: 2px solid transparent; border-radius: 0; font-size: 14px; }
.alarm-tabs button[aria-selected='true'] { border-bottom-color: var(--accent); color: var(--accent); font-weight: 650; }
.alarm-history-controls { display: flex; justify-content: flex-end; align-items: center; gap: 8px; margin-bottom: 10px; }
.alarm-history-controls button { flex-shrink: 0; padding: 5px 10px; font-size: 12px; }
.alarm-history-controls p { margin-right: auto; }
.alarm-detail { white-space: normal; overflow-wrap: anywhere; min-width: 145px; }
.alarm-priority { margin-left: 0; }
.alarm-empty { height: 165px; vertical-align: middle; }
</style>
