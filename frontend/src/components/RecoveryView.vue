<script setup>
import { computed, ref, shallowRef } from 'vue';

const props = defineProps({ state: Object, notice: Object, actor: Function, act: Function, notify: Function, busy: Boolean });
const dialog = ref(null);
const selected = shallowRef(null);
const form = ref({});
const submitted = ref(false);
const alarms = computed(() => {
    const commands = new Map(props.state?.commands.map(command => [command.id, command]));
    const recoveries = new Map(props.state?.recoveries.map(item => [item.command_id, item]));
    return (props.state?.alarms ?? []).map(alarm => ({
        ...alarm, command: commands.get(alarm.command_id), recovery: recoveries.get(alarm.command_id)
    }));
});
const expectedLocation = computed(() => {
    const step = selected.value?.step;
    if (!step) return '';
    if (step.kind !== 'transport') return step.location;
    return form.value.decision === 'completed' ? step.target : step.source;
});
const needsBarcode = computed(() => form.value.decision === 'completed' && selected.value?.step.capability === 'identity.scan');
const needsResult = computed(() => form.value.decision === 'completed' && selected.value?.step.capability === 'fluorescence.measure');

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
        <div class="card"><h2>报警与恢复中心</h2><p class="muted">确认报警只表示已知悉。解除阻塞需要设备事实或人工核实证据。</p>
            <div id="recovery-list">
                <article v-for="alarm in alarms" :key="alarm.command_id" class="recovery-card" :class="{ resolved: alarm.state === 'resolved' }">
                    <h3>{{ alarm.command?.step_id }} <span class="badge" :class="{ warn: alarm.state !== 'resolved' }">
                        {{ alarm.state === 'resolved' ? '已解决' : alarm.state === 'acknowledged' ? '已确认 · 待核实' : '待处理' }}</span></h3>
                    <p>{{ alarm.reason }}</p><small class="muted">命令 {{ alarm.command_id }} · 尝试 {{ alarm.command?.attempt }}</small>
                    <p v-if="alarm.recovery?.actor" class="muted">核实人 {{ alarm.recovery.actor }} · {{ alarm.recovery.reason }}</p>
                    <div v-if="alarm.state !== 'resolved'" class="actions">
                        <button :data-ack="alarm.command_id" :disabled="busy || alarm.state === 'acknowledged'" @click="acknowledge(alarm.command_id)">确认报警</button>
                        <button :data-resolve="alarm.command_id" class="primary" :disabled="busy" @click="open(alarm.command)">提交核实证据</button>
                    </div>
                </article>
                <div v-if="!alarms.length" class="empty">当前没有设备报警。</div>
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
