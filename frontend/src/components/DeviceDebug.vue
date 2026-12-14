<script setup>
import { computed, onMounted, ref } from 'vue';
import { request } from '../api.js';

const props = defineProps({ device: Object, connected: Boolean });
defineEmits(['back']);

const options = ref(null);
const capability = ref('');
const parameterValue = ref('');
const input = ref('');
const result = ref(null);
const error = ref('');
const loading = ref(false);
const running = ref(false);
const demo = computed(() => options.value?.demos.find(item => item.capability === capability.value));
const path = computed(() => `/api/v1/devices/${encodeURIComponent(props.device.id)}/debug`);
const format = value => JSON.stringify(value, null, 2);

function resetInput() {
    parameterValue.value = demo.value?.parameter?.default ?? '';
    input.value = format(demo.value?.input_data ?? {});
    result.value = null;
    error.value = '';
}

async function load() {
    if (!props.device || loading.value) return;
    loading.value = true;
    error.value = '';
    result.value = null;
    try {
        options.value = await request(path.value);
        capability.value = options.value.demos[0]?.capability ?? '';
        resetInput();
    } catch (err) {
        error.value = `无法加载调试动作：${err.message}`;
    } finally {
        loading.value = false;
    }
}

async function runDemo() {
    if (running.value || !demo.value || !props.device || !props.connected) return;
    result.value = null;
    error.value = '';
    let inputData;
    try {
        inputData = JSON.parse(input.value);
    } catch {
        error.value = '输入数据的 JSON 格式有误。';
        return;
    }
    if (!inputData || Array.isArray(inputData) || typeof inputData !== 'object') {
        error.value = '输入数据必须是 JSON 对象。';
        return;
    }

    running.value = true;
    try {
        result.value = await request(path.value, {
            capability: capability.value,
            parameter_value: parameterValue.value,
            input_data: inputData,
            expected_revision: options.value.workcell_revision,
        });
    } catch (err) {
        error.value = err.message;
        if (err.status === 409) options.value = null;
    } finally {
        running.value = false;
    }
}

onMounted(load);
</script>

<template>
    <section id="view-device-debug" aria-labelledby="page-name">
        <button type="button" class="debug-back" @click="$emit('back')">← 返回设备列表</button>
        <p v-if="!device" role="status" class="notice">该设备已从工作站移除。</p>
        <template v-else>
            <div class="card debug-device">
                <div>
                    <h2>{{ device.display_name ?? device.id }}</h2>
                    <code>{{ device.id }}</code>
                </div>
                <p class="muted">在独立的软件模拟器中运行 Demo，和工作站批次各自运行。</p>
            </div>
            <p v-if="loading" role="status" class="notice">正在加载调试动作…</p>
            <p v-if="error" role="alert" class="notice error">{{ error }}</p>
            <button v-if="!options && !loading" type="button" @click="load">重新加载调试动作</button>
            <p v-if="options && !options.demos.length" class="notice">这台设备暂无可用的模拟动作。</p>
            <div v-if="demo" class="debug-grid">
                <form class="card" @submit.prevent="runDemo">
                    <h2>动作与输入</h2>
                    <label>模拟动作
                        <select v-model="capability" :disabled="running" @change="resetInput">
                            <option v-for="item in options.demos" :key="item.capability" :value="item.capability">
                                {{ item.label }} · {{ item.capability }}
                            </option>
                        </select>
                    </label>
                    <label v-if="demo.parameter">{{ demo.parameter.label }}
                        <select v-if="demo.parameter.choices" v-model="parameterValue" :disabled="running" required>
                            <option v-for="value in demo.parameter.choices" :key="value" :value="value">{{ value }}</option>
                        </select>
                        <input v-else v-model.trim="parameterValue" :disabled="running" required maxlength="160">
                    </label>
                    <label>输入数据（JSON）
                        <textarea v-model="input" :disabled="running" rows="7" spellcheck="false" required></textarea>
                    </label>
                    <div class="actions">
                        <button class="primary" type="submit" :disabled="running || !connected">{{ running ? '运行中…' : '运行 Demo' }}</button>
                        <button type="button" :disabled="running" @click="resetInput">恢复示例输入</button>
                    </div>
                </form>
                <section class="card debug-result" aria-labelledby="debug-result-heading" aria-live="polite">
                    <h2 id="debug-result-heading">模拟输出</h2>
                    <template v-if="result">
                        <p class="debug-success" role="status">模拟完成 · {{ result.device_name }}</p>
                        <pre>{{ format(result.output_data) }}</pre>
                        <details>
                            <summary>查看运行记录</summary>
                            <pre>{{ format(result) }}</pre>
                        </details>
                    </template>
                    <p v-else class="muted">{{ running ? '正在运行模拟动作…' : '运行 Demo 后在这里查看返回数据。' }}</p>
                </section>
            </div>
        </template>
    </section>
</template>

<style scoped>
.debug-back { margin: 18px 0 14px; }
.debug-device { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px 20px; }
.debug-device h2 { margin-bottom: 2px; }
.debug-device code { color: var(--muted); overflow-wrap: anywhere; }
.debug-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 18px; }
.debug-grid textarea, .debug-result pre { font-family: Consolas, monospace; font-size: 13px; }
.debug-result pre { background: var(--paper); border-radius: 7px; padding: 14px; max-height: 340px; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; }
.debug-success { color: #167043; font-weight: 600; }
.debug-result summary { color: var(--accent); cursor: pointer; }
@media (max-width: 850px) { .debug-grid { grid-template-columns: minmax(0, 1fr); gap: 0; } }
</style>
