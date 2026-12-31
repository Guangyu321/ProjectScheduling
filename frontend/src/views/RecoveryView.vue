<script setup>
import { computed, ref, shallowRef } from 'vue';
import RecordQuery from './RecordQuery.vue';
import { acknowledgePath, recoveryPath } from '../api/batches.js';
import { displayId, deviceLabels } from '../utils/labels.js';

const props = defineProps({ active: Boolean, state: Object, notice: Object, actor: Function, act: Function, notify: Function, busy: Boolean });
const dialog = ref(null);
const selected = shallowRef(null);
const choices = shallowRef([]);
const mode = ref('verify');
const form = ref({});
const submitted = ref(false);
const tabs = [['live', '实时报警'], ['history', '历史记录']];
const tab = ref('live');
const tabList = ref(null);
const results = ref({ live: [], history: [] });
const alarmVersion = computed(() => JSON.stringify([props.state?.run_id, props.state?.alarms]));
const alarmStates = { open: '未确认', acknowledged: '已确认' };
const deviceLabel = computed(() => deviceLabels(props.state?.devices));
const timeFormat = new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit'
});
const formatTime = value => value ? timeFormat.format(new Date(value)) : '—';
const liveAlarms = computed(() => {
    const commands = new Map(props.state?.commands.map(command => [command.id, command]));
    const current = new Map(props.state?.alarms.map(a => [a.command_id, a.state]));
    return results.value.live.filter(a => current.has(a.command_id) && current.get(a.command_id) !== 'resolved')
        .map(a => ({ ...a, state: current.get(a.command_id), command: commands.get(a.command_id) }));
});
const alarmHistory = computed(() => results.value.history);
const decisions = {
    retry: { title: '重试当前步骤', submit: '确认重试', reason: true, note: '系统会用新命令重新派发当前步骤。' },
    continue: { title: '继续下一步', submit: '确认继续', reason: true, note: '记录当前步骤的报错和继续原因，然后执行后续步骤。' },
    skip: { title: '跳过当前步骤', submit: '确认跳过' },
    abandon: { title: '放弃当前步骤', submit: '确认放弃', note: '放弃当前步骤及依赖它的未执行步骤。' },
    verify: { title: '提交核实证据', submit: '保存证据并核实', note: '核实后需点击“继续运行”。已取消的批次会保留取消状态。' }
};
const action = computed(() => decisions[mode.value]);
const expectedLocations = computed(() => {
    const step = selected.value?.step;
    if (!step) return [];
    if (step.kind !== 'transport') return [step.location];
    return [form.value.decision === 'completed' ? step.target : step.source];
});
const needsBarcode = computed(() => form.value.decision === 'completed' && selected.value?.step.capability === 'identity.scan');
const needsResult = computed(() => form.value.decision === 'completed' && selected.value?.step.capability === 'fluorescence.measure');

function focusTab(index) {
    const next = (index + tabs.length) % tabs.length;
    tab.value = tabs[next][0];
    tabList.value.children[next].focus();
}

function selectCommand(commandId) {
    selected.value = choices.value.find(target => target.commandId === commandId);
    form.value = { decision: mode.value === 'verify' ? 'completed' : mode.value, plate: '', location: '', barcode: '', result: '', reason: '', observation: '', stopped: false };
    submitted.value = false;
}

function open(commands, decision = 'verify') {
    const { workflow, run_id: runId, version } = props.state;
    const steps = new Map(workflow?.steps.map(step => [step.id, step]));
    choices.value = commands.map(command => ({ commandId: command.id, step: steps.get(command.step_id), runId, version }));
    if (!choices.value.length) return;
    mode.value = decision;
    selectCommand(choices.value[0].commandId);
    if (mode.value === 'verify' || action.value.reason || choices.value.length > 1) dialog.value.showModal();
    else resolve();
}

defineExpose({ open });

function acknowledge(commandId) {
    try {
        props.act(acknowledgePath(commandId), { actor: props.actor(), expected_version: props.state.version });
    } catch (error) { props.notify(error.message, true); }
}

function resolve() {
    submitted.value = true;
    const fields = form.value;
    const target = selected.value;
    try {
        const verify = mode.value === 'verify';
        const body = { decision: fields.decision, actor: props.actor(), expected_version: target.version };
        if (verify || action.value.reason) body.reason = fields.reason;
        if (verify) {
            const evidence = { plate_id: fields.plate.trim(), location: fields.location.trim(), device_stopped: fields.stopped, observation: fields.observation };
            if (needsBarcode.value) evidence.barcode = fields.barcode.trim();
            if (needsResult.value) evidence.result = JSON.parse(fields.result);
            body.evidence = evidence;
        }
        props.act(recoveryPath(target.commandId, verify), body, {
            success: () => { if (dialog.value.open) dialog.value.close(); },
            conflict: state => {
                if (state.run_id === target.runId && state.recoveries.some(item => item.command_id === target.commandId && item.state === 'open')) {
                    target.version = state.version;
                }
            }
        });
    } catch (error) { props.notify(error.message, true); }
}
</script>

<template>
    <section v-show="active" class="view" id="view-recovery">
        <p v-if="state?.batch_group?.some(batch => batch.run_id !== state.run_id && batch.state === 'blocked')"
            class="notice error">其他批次正在等待核实。请在上方切换至对应批次，查看并处理报警。</p>
        <div class="card alarm-center">
            <div ref="tabList" class="alarm-tabs" role="tablist" aria-label="报警视图">
                <button v-for="([id, label], index) in tabs" :id="'alarm-tab-' + id" :key="id" type="button" role="tab"
                    :aria-controls="'alarm-panel-' + id" :aria-selected="tab === id" :tabindex="tab === id ? 0 : -1"
                    @click="tab = id" @keydown.left.prevent="focusTab(index - 1)" @keydown.right.prevent="focusTab(index + 1)"
                    @keydown.home.prevent="focusTab(0)" @keydown.end.prevent="focusTab(tabs.length - 1)">{{ label }}</button>
            </div>
            <div v-for="[id, label] in tabs" v-show="tab === id" :id="'alarm-panel-' + id" :key="id"
                role="tabpanel" :aria-labelledby="'alarm-tab-' + id">
                <RecordQuery :endpoint="'alarms/' + id" :active="active && tab === id" :refresh-key="alarmVersion"
                    :states="id === 'live' ? alarmStates : { ...alarmStates, resolved: '已解决' }"
                    placeholder="设备编号、批次、报警内容" @rows="results[id] = $event" />
                <p v-if="id === 'live' && liveAlarms.length" class="muted">确认报警后，仍需核实设备状态才能解除阻塞。</p>
                <div class="table-scroll" tabindex="0" role="region" :aria-label="label + '表格'">
                    <table>
                        <thead><tr><th>序号</th><th>报警设备</th><th>报警内容</th><th>报警详情</th><th>优先级</th><th>时间</th>
                            <th>{{ id === 'live' ? '操作' : '状态' }}</th></tr></thead>
                        <tbody>
                            <tr v-for="(alarm, index) in (id === 'live' ? liveAlarms : alarmHistory)" :key="alarm.command_id">
                                <td>{{ index + 1 }}</td><td>{{ deviceLabel(alarm.device_id) || '—' }}</td>
                                <td class="alarm-detail">{{ alarm.reason }}</td>
                                <td class="alarm-detail"><div>步骤 {{ alarm.step_id || '—' }}</div>
                                    <small class="muted">批次 {{ displayId(alarm.run_id) }} · 命令 {{ displayId(alarm.command_id) }}</small>
                                    <div v-if="alarm.recovery?.actor" class="muted">核实人 {{ alarm.recovery.actor }} · {{ alarm.recovery.reason }}</div>
                                </td>
                                <td><span class="badge warn alarm-priority">高</span></td>
                                <td><time v-if="alarm.occurred_at" :datetime="alarm.occurred_at">{{ formatTime(alarm.occurred_at) }}</time><span v-else>—</span></td>
                                <td v-if="id === 'live'">
                                    <div class="actions">
                                        <button type="button" :data-ack="alarm.command_id" :disabled="busy || alarm.state === 'acknowledged'"
                                            @click="acknowledge(alarm.command_id)">{{ alarm.state === 'acknowledged' ? '已确认' : '确认报警' }}</button>
                                        <button type="button" :data-resolve="alarm.command_id" class="primary" :disabled="busy || !alarm.command"
                                            @click="open([alarm.command])">提交核实证据</button>
                                    </div>
                                </td>
                                <td v-else>{{ alarm.state === 'resolved' ? '已解决' : alarm.state === 'acknowledged' ? '已确认 · 未解决' : '未解决' }}</td>
                            </tr>
                            <tr v-if="id === 'live' ? !liveAlarms.length : !alarmHistory.length">
                                <td colspan="7" class="empty alarm-empty">{{ id === 'live' ? '没有匹配的待处理报警。' : '没有匹配的历史报警。' }}</td>
                            </tr>
                        </tbody>
                    </table>
                </div>
            </div>
        </div>
    </section>
    <Teleport to="body">
        <dialog id="resolve-dialog" ref="dialog" aria-labelledby="resolve-title">
            <form id="resolve-form" @submit.prevent="resolve">
                <p v-if="submitted && notice?.error" class="form-error notice error">{{ notice.text }}</p>
                <h2 id="resolve-title">{{ action.title }}</h2>
                <label v-if="choices.length > 1">故障步骤<select :value="selected?.commandId" @change="selectCommand($event.target.value)">
                    <option v-for="target in choices" :key="target.commandId" :value="target.commandId">{{ target.step.id }}</option>
                </select></label>
                <p id="resolve-context" class="muted">步骤 {{ selected?.step.id }} · 板 {{ selected?.step.plate_id }}</p>
                <template v-if="mode === 'verify'">
                    <label>核实结论<select id="decision" v-model="form.decision">
                        <option value="completed">确认动作已完成</option><option value="not_started">确认未执行，允许新命令重试</option>
                    </select></label>
                    <p id="expected-location" class="form-note">请填写实际观察到的板 ID 与位置。可核实的位置为 {{ expectedLocations.join('、') }}。</p>
                    <div class="form-grid">
                        <label>观察到的板 ID<input id="observed-plate" v-model="form.plate" required></label>
                        <label>观察到的位置<input id="observed-location" v-model="form.location" required></label>
                    </div>
                    <label v-if="needsBarcode" id="barcode-field">实际条码<input id="observed-barcode" v-model="form.barcode"></label>
                    <label v-if="needsResult" id="result-field">测量结果 JSON<textarea id="observed-result" v-model="form.result"></textarea></label>
                    <label>现场观察记录<textarea id="observation" v-model="form.observation" required maxlength="4000"></textarea></label>
                    <label class="check"><input id="device-stopped" v-model="form.stopped" type="checkbox" required>已核实设备动作停止，可以进行状态核对</label>
                </template>
                <label v-if="mode === 'verify' || action.reason">{{ mode === 'verify' ? '核实理由' : '处理原因' }}<textarea id="resolve-reason" v-model.trim="form.reason" required maxlength="2000"></textarea></label>
                <p v-if="action.note" class="form-note">{{ action.note }}</p>
                <div class="dialog-actions"><button type="button" @click="dialog.close()">返回</button>
                    <button type="submit" :class="mode === 'abandon' ? 'danger' : 'primary'" :disabled="busy">{{ action.submit }}</button></div>
            </form>
        </dialog>
    </Teleport>
</template>

<style scoped>
.alarm-tabs { display: flex; gap: 12px; margin-bottom: 12px; border-bottom: 1px solid var(--line); }
.alarm-tabs button { background: transparent; border: 0; border-bottom: 2px solid transparent; border-radius: 0; font-size: 14px; }
.alarm-tabs button[aria-selected='true'] { border-bottom-color: var(--accent); color: var(--accent); font-weight: 650; }
.alarm-detail { white-space: normal; overflow-wrap: anywhere; min-width: 145px; }
.alarm-priority { margin-left: 0; }
.alarm-empty { height: 165px; vertical-align: middle; }
</style>
