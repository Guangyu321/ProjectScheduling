<script setup>
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue';
import { reserveSubmissionKey, runsPath } from '../api/batches.js';
import { previewRecipe } from '../api/recipes.js';
import { copy, recordKey } from '../utils/recipe.js';
import { batchRecipe, reachableLocations, resizePlates } from '../utils/batch.js';
import PlateCount from './PlateCount.vue';
import SamplePlateEditor from './SamplePlateEditor.vue';

const props = defineProps({
    bootstrap: Object, records: Array, setup: Object, active: Boolean, nextBatch: Boolean,
    canStart: Boolean, actor: Function, act: Function, notify: Function
});
const emit = defineEmits(['close', 'edit', 'refresh']);
const cell = computed(() => props.bootstrap.workcell);
const locations = computed(() => reachableLocations(cell.value));
const plateTypes = computed(() => [...new Set(locations.value.flatMap(slot => slot.plate_types))]);
const selected = ref('');
const recipe = ref(null);
const scenario = ref('normal');
const submitting = ref(false);
const error = ref('');
const report = shallowRef(null);
const previewError = ref('');
const previewing = ref(false);
const available = computed(() => !!recipe.value && !props.setup.parallel);
const revision = ref(0);
let runKey;
let disposed = false;
onBeforeUnmount(() => { disposed = true; });

const route = computed(() => {
    const plates = recipe.value.plates;
    const first = plates[0];
    const same = plates.every(p => p.type === first.type && p.initial_location === first.initial_location && p.final_location === first.final_location);
    return same ? [first.type, first.initial_location + ' → ' + first.final_location].join('　') : '多种板型或板位';
});

function choose(key, defaults = {}) {
    const record = props.records.find(item => recordKey(item) === key);
    selected.value = record ? key : '';
    recipe.value = null;
    error.value = '';
    if (!record) return;
    try {
        recipe.value = batchRecipe(record.recipe, cell.value, defaults.count, defaults.mode);
    } catch (e) {
        recipe.value = batchRecipe(record.recipe, cell.value);
        error.value = e.message;
    }
}

watch(() => props.records, records => {
    if (selected.value && records.some(r => recordKey(r) === selected.value)) return;
    const preferred = props.setup.id;
    if (!selected.value && preferred && records.some(r => recordKey(r) === preferred)) choose(preferred, props.setup);
    else if (!selected.value && !preferred && records.length) choose(recordKey(records[0]));
    else choose('');
}, { immediate: true });

function resize(count) {
    try {
        recipe.value.plates = resizePlates(recipe.value.plates, count, cell.value);
    } catch (e) {
        error.value = e.message;
    }
}

watch([recipe, scenario, cell], () => {
    runKey = null;
    error.value = '';
    report.value = null;
    previewError.value = '';
    revision.value++;
}, { deep: true, flush: 'sync' });

async function preview() {
    if (previewing.value || !available.value || submitting.value) return;
    const requested = revision.value;
    previewing.value = true;
    report.value = null;
    previewError.value = '';
    try {
        const result = await previewRecipe(copy(recipe.value));
        if (!disposed && requested === revision.value) report.value = result;
    } catch (e) {
        if (!disposed && requested === revision.value) previewError.value = e.message;
    } finally {
        previewing.value = false;
    }
}

async function start() {
    if (submitting.value || !props.canStart || !recipe.value) return;
    submitting.value = true;
    error.value = '';
    const submitted = revision.value;
    try {
        const actor = props.actor();
        const key = runKey ?? await reserveSubmissionKey();
        if (disposed || revision.value !== submitted || !props.canStart || !props.active) return;
        runKey = key;
        await props.act(runsPath, {
            key, actor, scenario: scenario.value, parallel: !!props.setup.parallel, recipe: copy(recipe.value)
        }, { success: () => emit('close'), failure: e => { error.value = e.message; } });
    } catch (e) {
        error.value = e.message;
        props.notify(e.message, true, e.requestId);
    } finally { submitting.value = false; }
}
defineExpose({ available, preview, report, previewing, previewError, submitting });
</script>

<template>
    <fieldset class="card run-setup" :disabled="submitting">
        <div class="card-title">
            <h2>{{ setup.parallel ? '加入并行批次' : nextBatch ? '下一批运行' : '本次运行' }}<span class="badge">待启动</span></h2>
            <div class="actions">
                <button v-if="setup.parallel" @click="emit('close')">取消加入</button>
                <button @click="emit('refresh')">刷新模板</button>
                <button v-if="!records.length" class="primary" @click="emit('edit')">去流程编排 →</button>
                <button v-else id="new-run" class="primary" :disabled="!canStart || !recipe || submitting" @click="start">
                    {{ submitting ? '提交中…' : setup.parallel ? '加入并运行' : '▷ 开始仿真' }}
                </button>
            </div>
        </div>
        <p v-if="setup.parallel" class="muted">新批次将与当前批次共享设备和板位，并成为当前控制对象。</p>
        <p v-if="!records.length" class="muted">暂无已保存流程。请在流程编排中保存模板后再配置批次。</p>
        <div v-else class="batch-fields">
            <label>已保存流程<select id="run-template" :value="selected" @change="choose($event.target.value)">
                <option value="" disabled>原版本不可用，请重新选择</option>
                <option v-for="item in records" :key="recordKey(item)" :value="recordKey(item)">
                    {{ item.recipe.name }} · v{{ item.recipe.version }}{{ item.builtin ? '（模拟流程）' : '' }}
                </option>
            </select></label>
            <template v-if="recipe">
                <PlateCount id="plate-count" label="样本板数量（块）" :count="recipe.plates.length" @change="resize" />
                <label>多板执行方式<select id="run-mode" v-model="recipe.execution_mode">
                    <option value="serial">逐板执行</option><option value="parallel">交错执行</option>
                </select></label>
                <label>模拟场景<select id="scenario" v-model="scenario">
                    <option value="normal">正常执行</option>
                    <option value="lost_ack">步骤回执丢失 · 自动查询后继续</option>
                    <option value="unknown">动作结果未知 · 进入人工恢复</option>
                </select></label>
            </template>
        </div>
        <p v-if="error" role="alert" class="notice error">{{ error }}</p>
        <div v-if="recipe" class="batch-details">
            <span class="muted">{{ route }}</span>
            <SamplePlateEditor :key="selected" :plates="recipe.plates" :locations="locations" :plate-types="plateTypes"
                @change="recipe.plates = $event" />
        </div>
    </fieldset>
</template>

<style scoped>
.run-setup { min-width:0; margin-inline:0; --flow-muted:#687f96; --flow-border:#dce5ef; }
.card-title { flex-wrap:wrap; }
.card-title h2 { margin:0; }
.actions button { font-size:14px; }
.batch-fields { display:grid; grid-template-columns:minmax(0,1.6fr) minmax(145px,0.9fr) repeat(2,minmax(0,1fr)); gap:18px; margin:18px 0; }
.batch-fields > label { display:grid; gap:5px; color:#526b82; font-size:13px; min-width:0; }
.batch-fields select { width:100%; height:40px; font-size:14px; padding:6px 9px; }
.batch-details { border-top:1px solid var(--line); padding-top:14px; }
.batch-details > span { float:right; overflow-wrap:anywhere; }
@media(max-width:1040px) { .batch-fields { grid-template-columns:repeat(2,minmax(0,1fr)); } }
@media(max-width:560px) { .batch-fields { grid-template-columns:minmax(0,1fr); gap:10px; } .batch-details > span { float:none; display:block; } }
</style>
