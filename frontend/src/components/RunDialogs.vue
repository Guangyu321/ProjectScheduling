<script setup>
import { ref, shallowRef } from 'vue';

const props = defineProps({ actor: Function, act: Function, notify: Function, notice: Object, busy: Boolean });
const newDialog = ref(null);
const cancelDialog = ref(null);
const runOptions = shallowRef([]);
const selectedId = ref('');
const summary = ref('');
const scenario = ref('normal');
const reason = ref('');
const dialogError = ref(false);
let runKey;
let recipe;
let cancelTarget;

function prepareRun() {
    const selected = runOptions.value.find(item => item.id === selectedId.value);
    recipe = selected?.snapshot();
    summary.value = selected?.summary ?? '请选择流程模板。';
    runKey = crypto.randomUUID();
}

function openNew(options, preferred) {
    runOptions.value = options;
    selectedId.value = [preferred, selectedId.value].find(id => options.some(item => item.id === id)) ?? options[0]?.id ?? '';
    prepareRun();
    dialogError.value = false;
    newDialog.value.showModal();
}

function createRun() {
    dialogError.value = true;
    try {
        if (!recipe) throw new Error('请选择流程模板。');
        props.act('/api/v1/runs', { key: runKey, scenario: scenario.value, recipe, actor: props.actor() },
            { success: () => newDialog.value.close() });
    } catch (error) { props.notify(error.message, true); }
}

function openCancel(state) {
    cancelTarget = { runId: state.run_id, version: state.version };
    reason.value = '';
    dialogError.value = false;
    cancelDialog.value.showModal();
}

function cancelRun() {
    dialogError.value = true;
    try {
        props.act(`/api/v1/runs/${cancelTarget.runId}/cancel`, {
            actor: props.actor(), expected_version: cancelTarget.version, reason: reason.value
        }, {
            success: () => cancelDialog.value.close(),
            conflict: state => {
                if (state.run_id === cancelTarget.runId) cancelTarget.version = state.version;
            }
        });
    } catch (error) { props.notify(error.message, true); }
}

defineExpose({ openNew, openCancel });
</script>

<template>
    <dialog id="new-dialog" ref="newDialog">
        <form id="new-form" @submit.prevent="createRun">
            <p v-if="dialogError && notice?.error" class="form-error notice error">{{ notice.text }}</p>
            <h2>新建模拟批次</h2>
            <label>实验流程<select id="run-template" v-model="selectedId" @change="prepareRun">
                <option v-for="option in runOptions" :key="option.id" :value="option.id">{{ option.label }}</option>
            </select></label>
            <p id="new-summary" class="muted">{{ summary }}</p>
            <label>运行场景<select id="scenario" v-model="scenario" @change="prepareRun">
                <option value="normal">正常执行</option>
                <option value="lost_ack">步骤回执丢失 · 自动查询后继续</option>
                <option value="unknown">动作结果未知 · 进入人工恢复</option>
            </select></label>
            <p class="form-note">使用独立运行目录保存记录。</p>
            <div class="dialog-actions"><button type="button" @click="newDialog.close()">返回</button>
                <button class="primary" type="submit" :disabled="busy">创建并运行</button></div>
        </form>
    </dialog>
    <dialog id="cancel-dialog" ref="cancelDialog">
        <form id="cancel-form" @submit.prevent="cancelRun">
            <p v-if="dialogError && notice?.error" class="form-error notice error">{{ notice.text }}</p>
            <h2>取消当前批次</h2>
            <p class="muted">尚未派发的步骤将取消，在途动作需要等待完成或核实。</p>
            <label>取消原因<textarea id="cancel-reason" v-model="reason" required maxlength="2000" placeholder="填写取消原因"></textarea></label>
            <div class="dialog-actions"><button type="button" @click="cancelDialog.close()">返回</button>
                <button type="submit" class="danger" :disabled="busy">确认取消</button></div>
        </form>
    </dialog>
</template>
