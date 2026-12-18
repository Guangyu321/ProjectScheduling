<script setup>
import { ref, shallowRef } from 'vue';
import { runsPath } from '../api/batches.js';

const props = defineProps({ actor: Function, act: Function, notify: Function, notice: Object, busy: Boolean });
const newDialog = ref(null);
const runOptions = shallowRef([]);
const exampleErrors = shallowRef([]);
const selectedId = ref('');
const summary = ref('');
const scenario = ref('normal');
const dialogError = ref(false);
const parallel = ref(false);
let runKey;
let recipe;

function prepareRun() {
    const selected = runOptions.value.find(item => item.id === selectedId.value);
    recipe = selected?.snapshot();
    summary.value = selected?.summary ?? '请选择流程模板。';
    runKey = crypto.randomUUID();
}

function openNew({ options, errors }, preferred, join = false) {
    parallel.value = join;
    runOptions.value = options;
    exampleErrors.value = errors;
    selectedId.value = [preferred, selectedId.value].find(id => options.some(item => item.id === id)) ?? options[0]?.id ?? '';
    prepareRun();
    dialogError.value = false;
    newDialog.value.showModal();
}

function createRun() {
    dialogError.value = true;
    try {
        if (!recipe) throw new Error('请选择流程模板。');
        props.act(runsPath, { key: runKey, scenario: scenario.value, parallel: parallel.value, recipe, actor: props.actor() },
            { success: () => newDialog.value.close() });
    } catch (error) { props.notify(error.message, true); }
}

defineExpose({ openNew });
</script>

<template>
    <dialog id="new-dialog" ref="newDialog">
        <form id="new-form" @submit.prevent="createRun">
            <p v-if="dialogError && notice?.error" class="form-error notice error">{{ notice.text }}</p>
            <h2>{{ parallel ? '加入并行批次' : '新建模拟批次' }}</h2>
            <label>实验流程<select id="run-template" v-model="selectedId" @change="prepareRun">
                <option v-for="option in runOptions" :key="option.id" :value="option.id">{{ option.label }}</option>
            </select></label>
            <p id="new-summary" class="muted">{{ summary }}</p>
            <p v-for="error in exampleErrors" :key="error" class="form-error notice error" role="alert">示例未加载 · {{ error }}</p>
            <label>运行场景<select id="scenario" v-model="scenario" @change="prepareRun">
                <option value="normal">正常执行</option>
                <option value="lost_ack">步骤回执丢失 · 自动查询后继续</option>
                <option value="unknown">动作结果未知 · 进入人工恢复</option>
            </select></label>
            <p v-if="parallel" class="form-note">现有批次将继续运行。各批次共享设备和板位，新批次将成为当前控制对象。</p>
            <p v-else class="form-note">使用独立运行目录保存记录。</p>
            <div class="dialog-actions"><button type="button" @click="newDialog.close()">返回</button>
                <button class="primary" type="submit" :disabled="busy">创建并运行</button></div>
        </form>
    </dialog>
</template>
