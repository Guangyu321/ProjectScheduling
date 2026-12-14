<script setup>
import { computed, nextTick, ref, shallowRef, watch } from 'vue';
import { request } from '../api.js';
import { deviceLabels, downloadJson } from '../labels.js';
import { appearance, closingControls, comparisons, conditionFields, controlLabel, controls, createControl, endId, loopControls, paletteDragType, startId } from '../flow-steps.js';
import PreviewTimeline from './PreviewTimeline.vue';
import SamplePlateEditor from './SamplePlateEditor.vue';
import WorkflowActionFields from './WorkflowActionFields.vue';
import WorkflowStepList from './WorkflowStepList.vue';

const props = defineProps({ bootstrap: Object, devices: Array, actor: Function, notify: Function, showSettings: Boolean });
const emit = defineEmits(['ready', 'open-run', 'navigate']);
const key = 'labflow.recipe-draft.v1';
const actionLibraryKey = 'labflow.custom-actions.v1';
const draft = ref(null);
const baseVersion = ref(0);
const dirty = ref(false);
const working = ref(false);
const records = shallowRef([]);
const selected = ref('');
const preview = shallowRef(null);
const previewSummary = computed(() => {
    const summary = preview.value?.summary;
    if (!summary) return '';
    const processes = summary.processes ?? summary.steps - summary.transports;
    const duration = Number(summary.duration_s.toFixed(2));
    return `预演通过：${summary.plates} 块板，共 ${summary.steps} 个执行步骤（设备 ${processes}，转运 ${summary.transports}），预计 ${duration} 秒。`;
});
const fileInput = ref(null);
const stepList = ref(null);
const manualActionDialog = ref(null);
const manualAction = ref(null);
const manualActionError = ref('');
const savingAction = ref(false);
const customActions = shallowRef(readCustomActions());
const previewDialog = ref(null);
const clearDialog = ref(null);
const templateDialog = ref(null);
const templateAction = shallowRef(null);
const templateName = ref('');
const deleteScope = ref('version');
const templateError = ref('');
const selectedNode = ref(null);
const selectedPaletteKey = ref(null);
const search = ref('');
const cell = computed(() => props.bootstrap?.workcell);
const deviceLabel = computed(() => deviceLabels(cell.value?.devices));
const catalog = computed(() => props.bootstrap?.operation_catalog ?? []);
const locations = computed(() => cell.value?.locations.filter(location =>
    cell.value.transport.reachable_locations.includes(location.id)) ?? []);
const plateTypes = computed(() => [...new Set(locations.value.flatMap(location => location.plate_types))]);
const status = computed(() => {
    if (!draft.value) return '';
    if (dirty.value) return '未保存的修改' + (baseVersion.value ? ' · 基于 v' + baseVersion.value : '');
    if (draft.value.id.startsWith('builtin_')) return '内置模板 · 可另存';
    return baseVersion.value ? '已保存 · v' + baseVersion.value : '新流程草稿';
});
const copy = value => JSON.parse(JSON.stringify(value));
const freshId = prefix => prefix + '_' + crypto.randomUUID().replaceAll('-', '').slice(0, 12);
const recordKey = record => `${record.recipe.id}@${record.recipe.version}`;
const selectedTemplate = computed(() => records.value.find(record => recordKey(record) === selected.value));
const templateTitles = { rename: '重命名模板', copy: '保存模板副本', delete: '删除模板' };
const operation = capability => catalog.value.find(item => item.capability === capability);
const label = capability => operation(capability)?.label || capability;
const stepLabel = item => item.control ? controlLabel(item.control) : item.name?.trim() || label(item.capability) || '未命名动作';
const selectedIndex = computed(() => draft.value?.operations.findIndex(item => item.id === selectedNode.value) ?? -1);
const palettePreview = computed(() => selectedPaletteKey.value ? createStep(selectedPaletteKey.value, selectedPaletteKey.value) : null);
const selectedOperation = computed(() => draft.value?.operations[selectedIndex.value] ?? palettePreview.value);
const visibleCatalog = computed(() => {
    const filter = search.value.trim().toLowerCase();
    return catalog.value.filter(entry => [entry.label, entry.capability, ...entry.devices.map(deviceLabel.value)]
        .some(value => value.toLowerCase().includes(filter)));
});
const visibleControls = computed(() => controls.filter(item => item.label.toLowerCase().includes(search.value.trim().toLowerCase())));
const visibleCustomActions = computed(() => {
    const filter = search.value.trim().toLowerCase();
    return customActions.value.filter(action => [action.name, label(action.capability)]
        .some(value => value.toLowerCase().includes(filter)));
});
const controlNodes = [{ id: startId, label: '开始', letter: 'S', color: 'start' }, { id: endId, label: '结束', letter: 'E', color: 'end' }];

function readCustomActions() {
    try {
        const saved = JSON.parse(localStorage.getItem(actionLibraryKey));
        return Array.isArray(saved) ? saved.filter(item => item?.custom === true &&
            typeof item.id === 'string' && typeof item.name === 'string' && typeof item.capability === 'string') : [];
    } catch {
        return [];
    }
}

function persist() {
    try { localStorage.setItem(key, JSON.stringify({ draft: draft.value, baseVersion: baseVersion.value, dirty: dirty.value })); }
    catch { /* Saved templates remain available. */ }
}

function adopt(recipe, version = 0, modified = true) {
    draft.value = copy(recipe);
    baseVersion.value = version;
    dirty.value = modified;
    selectNode(null);
    stepList.value?.reveal(startId);
    persist();
    preview.value = null;
}

function changed() {
    dirty.value = true;
    persist();
    preview.value = null;
}

function latestTemplate(id) {
    return records.value.filter(record => record.recipe.id === id)
        .reduce((latest, record) => !latest || record.recipe.version > latest.recipe.version ? record : latest, null);
}

async function reloadTemplates() {
    records.value = await request('/api/v1/recipes');
    if (!records.value.some(record => recordKey(record) === selected.value)) {
        selected.value = records.value[0] ? recordKey(records.value[0]) : '';
    }
}

watch(() => props.bootstrap, async bootstrap => {
    if (!bootstrap) return;
    if (!draft.value) {
        draft.value = copy(bootstrap.default_recipe);
        try {
            const saved = JSON.parse(localStorage.getItem(key));
            if (saved?.draft && typeof saved.draft.name === 'string' && typeof saved.draft.id === 'string' &&
                Array.isArray(saved.draft.operations) && saved.draft.operations.every(item => typeof item?.capability === 'string' || typeof item?.control === 'string') &&
                Array.isArray(saved.draft.plates) && saved.draft.plates.every(item => typeof item?.id === 'string')) {
                if (saved.draft.id === 'builtin_standard') {
                    if (saved.dirty) adopt({ ...saved.draft, id: freshId('recipe'), version: 1 });
                    else persist();
                } else {
                    draft.value = saved.draft;
                    baseVersion.value = saved.baseVersion || 0;
                    dirty.value = Boolean(saved.dirty);
                }
            }
        } catch { /* The default recipe remains available. */ }
        records.value = [{ recipe: bootstrap.default_recipe, builtin: true }];
        selected.value = recordKey(records.value[0]);
    }
    const builtin = bootstrap.default_recipe;
    if (!dirty.value && builtin.id.startsWith('builtin_') && draft.value.id === builtin.id && draft.value.version < builtin.version) {
        adopt(builtin, 0, false);
    }
    try { await reloadTemplates(); }
    catch (error) { props.notify('无法读取已保存模板：' + error.message, true); }
    emit('ready', true);
}, { immediate: true });

async function perform(action, onError) {
    if (working.value) return;
    working.value = true;
    try { await action(); }
    catch (error) {
        props.notify(error.message, true);
        await onError?.(error);
    } finally { working.value = false; }
}

function startPaletteDrag(event, item) {
    if (working.value) return event.preventDefault();
    event.dataTransfer.setData(paletteDragType, item);
    event.dataTransfer.effectAllowed = 'copy';
}

function selectNode(id) {
    selectedPaletteKey.value = null;
    selectedNode.value = id;
}

function previewPaletteNode(key) {
    selectedNode.value = null;
    selectedPaletteKey.value = key;
}

async function openManualAction() {
    manualAction.value = { id: freshId('action'), name: '', custom: true, capability: '' };
    manualActionError.value = '';
    await nextTick();
    manualActionDialog.value.showModal();
}

function closeManualAction() {
    manualAction.value = null;
    manualActionDialog.value.close();
}

function updateManualAction(fields) {
    Object.assign(manualAction.value, fields);
    manualActionError.value = '';
}

function bindManualAction(capability) {
    const configured = configureCustomAction(manualAction.value, capability);
    if (configured) manualAction.value = configured;
    manualActionError.value = '';
}

async function saveManualAction() {
    if (savingAction.value) return;
    const step = { ...manualAction.value, name: manualAction.value.name.trim() };
    savingAction.value = true;
    manualActionError.value = '';
    try {
        const result = await request('/api/v1/recipes/validate-action', { step });
        const nextActions = [...customActions.value, result.step];
        try { localStorage.setItem(actionLibraryKey, JSON.stringify(nextActions)); }
        catch { throw new Error('无法保存到本机动作库，请检查浏览器存储空间。'); }
        customActions.value = nextActions;
        search.value = '';
        previewPaletteNode(result.step.id);
        closeManualAction();
        await nextTick();
        document.getElementById(result.step.id)?.focus();
    } catch (error) {
        manualActionError.value = error.message;
    } finally {
        savingAction.value = false;
    }
}

function createStep(key, id) {
    if (controls.some(item => item.id === key)) return createControl(id, key);
    const customAction = customActions.value.find(action => action.id === key);
    if (customAction) return { ...copy(customAction), id };
    const entry = operation(key);
    if (!entry) return null;
    return {
        id, capability: key, estimated_duration_s: entry.estimated_duration_s, timeout_s: entry.timeout_s,
        ...(key === 'plate.transport' ? { device_id: entry.devices[0], source: '', target: '' } : { method_id: entry.method_id })
    };
}

function configureCustomAction(action, capability) {
    const { id, name, enabled = true } = action;
    const defaults = capability ? createStep(capability, id) : { id, capability: '' };
    return defaults ? { ...defaults, name, enabled, custom: true } : null;
}

function bindCustomAction(capability) {
    const configured = configureCustomAction(selectedOperation.value, capability);
    if (!configured) return;
    draft.value.operations[selectedIndex.value] = configured;
    changed();
}

function updateAction(fields) {
    Object.assign(selectedOperation.value, fields);
    changed();
}

function addOperation(key, index = draft.value.operations.length) {
    const row = createStep(key, freshId('step'));
    if (row) insertStep(row, index);
}

function insertStep(row, index) {
    const list = draft.value.operations;
    if (list.length >= 100 || (!row.control && list.filter(item => !item.control).length >= 50)) {
        return props.notify('每个流程最多 100 个节点、50 个设备步骤。', true);
    }
    list.splice(index, 0, row);
    selectNode(row.id);
    changed();
    stepList.value?.reveal(row.id);
}

function reorder(id, target) {
    const list = draft.value.operations;
    const index = list.findIndex(item => item.id === id);
    if (index < 0 || target === index || target === index + 1) return;
    const [row] = list.splice(index, 1);
    list.splice(target > index ? target - 1 : target, 0, row);
    selectNode(id);
    changed();
    stepList.value?.reveal(id);
}

function editOperation(index, action) {
    const list = draft.value.operations;
    const row = list[index];
    if (!row) return;
    if (action === 'remove') {
        list.splice(index, 1);
        selectedNode.value = list[index]?.id ?? list[index - 1]?.id ?? null;
    }
    if (action === 'duplicate') {
        if (list.length >= 100 || (!row.control && list.filter(item => !item.control).length >= 50)) {
            return props.notify('每个流程最多 100 个节点、50 个设备步骤。', true);
        }
        const id = freshId('step');
        list.splice(index + 1, 0, { ...copy(row), id });
        selectedNode.value = id;
    }
    if (action === 'toggle' && !closingControls.has(row.control)) row.enabled = row.enabled === false;
    if (action === 'up' || action === 'down') {
        const target = index + (action === 'up' ? -1 : 1);
        if (target < 0 || target >= list.length) return;
        [list[index], list[target]] = [list[target], list[index]];
    }
    changed();
    if (selectedNode.value) stepList.value?.reveal(selectedNode.value);
}

function setConditionField(item, field) {
    item.condition = { field, operator: 'eq', value: field === 'iteration' ? 1 : '' };
    changed();
}

function updatePlates(plates) {
    draft.value.plates = plates;
    changed();
}

function load() {
    return perform(async () => {
        const id = selected.value;
        await reloadTemplates();
        const record = records.value.find(item => recordKey(item) === id);
        if (!record) throw new Error('未找到模板，请刷新后重试。');
        selected.value = id;
        adopt(record.recipe, record.builtin ? 0 : record.recipe.version, false);
    });
}

function blank() {
    adopt({ ...copy(props.bootstrap.default_recipe), id: freshId('recipe'), name: '新实验流程',
        version: 1, execution_mode: 'serial', operations: [] });
}

function openTemplateAction(mode) {
    const record = selectedTemplate.value;
    if (!record || (record.builtin && mode !== 'copy')) return;
    const recipe = mode === 'rename' ? latestTemplate(record.recipe.id).recipe : record.recipe;
    templateAction.value = { mode, recipe: copy(recipe), latestVersion: latestTemplate(recipe.id).recipe.version };
    templateName.value = mode === 'copy' ? (recipe.name.slice(0, 97) + ' 副本') : recipe.name;
    deleteScope.value = 'version';
    templateError.value = '';
    templateDialog.value.showModal();
}

function manageTemplate() {
    return perform(async () => {
        const { mode, recipe, latestVersion } = templateAction.value;
        const actor = props.actor();
        const identity = { recipe_id: recipe.id, actor, expected_version: latestVersion };
        templateError.value = '';
        if (mode === 'delete') {
            const result = await request('/api/v1/recipes/delete', { ...identity, version: recipe.version, scope: deleteScope.value });
            if (draft.value.id === recipe.id && result.deleted_versions.includes(baseVersion.value)) {
                adopt({ ...draft.value, id: freshId('recipe'), version: 1 });
            }
            await reloadTemplates();
            const remaining = latestTemplate(recipe.id);
            if (remaining) selected.value = recordKey(remaining);
            props.notify(`已从模板库删除 ${result.deleted_versions.length} 个版本。`);
        } else {
            const name = templateName.value.trim();
            if (!name) throw new Error('请填写模板名称。');
            const saved = mode === 'rename'
                ? await request('/api/v1/recipes/rename', { ...identity, name })
                : await request('/api/v1/recipes', { recipe: { ...recipe, name, id: freshId('recipe'), version: 1 }, actor, expected_version: 0 });
            if (mode === 'rename' && draft.value.id === recipe.id && baseVersion.value === latestVersion) {
                const current = dirty.value ? { ...draft.value, name, version: saved.recipe.version } : saved.recipe;
                adopt(current, saved.recipe.version, dirty.value);
            }
            await reloadTemplates();
            selected.value = recordKey(saved);
            props.notify(`已保存“${saved.recipe.name}” v${saved.recipe.version}。`);
        }
        templateDialog.value.close();
    }, error => { templateError.value = error.message; });
}

function savedAt(record) {
    return record.saved_at ? new Date(record.saved_at).toLocaleString() : '';
}

function clearSteps() {
    draft.value.operations = [];
    selectNode(null);
    changed();
    clearDialog.value.close();
}

function previewDraft(showTimeline = true) {
    return perform(async () => {
        preview.value = null;
        preview.value = await request('/api/v1/recipes/preview', { recipe: copy(draft.value) });
        props.notify(showTimeline ? previewSummary.value : '校验通过，可保存或运行流程。');
        if (showTimeline) {
            await nextTick();
            previewDialog.value.showModal();
        }
    });
}

function save(asNew) {
    return perform(async () => {
        const recipe = copy(draft.value);
        let expected = baseVersion.value;
        if (asNew || recipe.id.startsWith('builtin_')) {
            recipe.id = freshId('recipe');
            recipe.version = 1;
            expected = 0;
        }
        const saved = await request('/api/v1/recipes', { recipe, actor: props.actor(), expected_version: expected });
        adopt(saved.recipe, saved.recipe.version, false);
        await reloadTemplates();
        selected.value = recordKey(saved);
        props.notify(`流程“${saved.recipe.name}”已保存为 v${saved.recipe.version}。`);
    });
}

function importRecipe(event) {
    const input = event.target;
    const file = input.files[0];
    input.value = '';
    if (!file) return;
    perform(async () => {
        if (file.size > 1024 * 1024) throw new Error('流程文件不能超过 1 MiB。');
        const data = JSON.parse(await file.text());
        const report = await request('/api/v1/recipes/preview', { recipe: data });
        adopt({ ...data, id: freshId('recipe'), version: 1 });
        preview.value = report;
        props.notify(previewSummary.value);
        props.notify('流程已导入为新草稿，可以修改或保存为模板。');
    });
}

function runOptions() {
    function createOption(id, title, recipe, modified = false) {
        const frozen = copy(recipe);
        return {
            id, label: title,
            summary: `${frozen.name} · ${frozen.plates.length} 块板 · ${frozen.execution_mode === 'parallel' ? '交错执行' : '逐板执行'}：${frozen.operations.filter(item => item.enabled !== false).map(stepLabel).join(' → ') || '尚未添加启用步骤'}`,
            snapshot: () => modified ? { ...copy(frozen), id: freshId('draft'), version: 1 } : copy(frozen)
        };
    }
    return [
        ...records.value.map(record => createOption(recordKey(record), `${record.recipe.name} · v${record.recipe.version}`, record.recipe)),
        createOption('__draft', '当前编排内容' + (dirty.value ? '（未保存）' : ''), draft.value, dirty.value)
    ];
}

defineExpose({ runOptions });
</script>

<template>
    <section id="view-composer" class="view">
        <p v-if="!draft" class="card muted">工作站连接后可以编辑流程。</p>
        <fieldset v-else class="flow-editor" :disabled="working">
            <div class="flow-toolbar">
                <div class="flow-toolbar-left">
                    <div class="flow-meta" :title="draft.name">
                        <span>流程模板 · {{ draft.name }} · v{{ draft.version }}</span>
                        <span id="recipe-status" class="flow-status" :class="{ modified: dirty }">{{ status }}</span>
                    </div>
                </div>
                <div class="flow-actions">
                    <button id="save-recipe" type="button" class="flow-primary" @click="save(false)"><span aria-hidden="true">▣</span> 保存流程</button>
                    <template v-if="!showSettings">
                        <button id="validate-recipe" type="button" @click="previewDraft(false)"><span aria-hidden="true">☑</span> 校验</button>
                        <button id="run-recipe" type="button" class="flow-primary" @click="emit('open-run', '__draft')"><span aria-hidden="true">▷</span> 运行流程</button>
                        <button id="preview-recipe" type="button" @click="previewDraft()"><span aria-hidden="true">↻</span> 仿真预览</button>
                        <button id="export-recipe" type="button" @click="downloadJson(draft, draft.id + '.json')"><span aria-hidden="true">↓</span> 导出流程</button>
                        <button id="import-recipe" type="button" @click="fileInput.click()">导入流程</button>
                        <button id="clear-flow" type="button" class="flow-ghost" :disabled="!draft.operations.length" @click="clearDialog.showModal()">清空步骤</button>
                    </template>
                    <input id="recipe-file" ref="fileInput" type="file" accept=".json,application/json" hidden @change="importRecipe">
                </div>
            </div>
            <section v-show="showSettings" id="flow-settings-panel" class="flow-settings-panel"
                aria-labelledby="page-name" @keydown.esc.prevent="emit('navigate', 'composer')">
                <div class="flow-settings-form">
                    <div class="flow-fields">
                        <label>已保存模板<select id="recipe-template" v-model="selected">
                            <option v-for="record in records" :key="recordKey(record)" :value="recordKey(record)">
                                {{ record.recipe.name }} · v{{ record.recipe.version }}{{ record.builtin ? '（内置）' : '' }}
                            </option>
                        </select></label>
                        <div class="flow-property-actions">
                            <button id="load-recipe" type="button" :disabled="!selected" @click="load">加载模板</button>
                            <button id="rename-template" type="button" :disabled="!selectedTemplate || selectedTemplate.builtin" @click="openTemplateAction('rename')">重命名</button>
                            <button id="copy-template" type="button" :disabled="!selectedTemplate" @click="openTemplateAction('copy')">另存副本</button>
                            <button id="delete-template" type="button" class="danger" :disabled="!selectedTemplate || selectedTemplate.builtin" @click="openTemplateAction('delete')">删除</button>
                        </div>
                        <p v-if="selectedTemplate?.saved_at" class="flow-property-hint">{{ savedAt(selectedTemplate) }} · {{ selectedTemplate.actor }}</p>
                        <div class="flow-property-actions">
                            <button id="blank-recipe" type="button" @click="blank">新建流程</button>
                            <button id="save-recipe-as" type="button" @click="save(true)">另存当前草稿</button>
                        </div>
                    </div>
                    <div class="flow-fields">
                        <label>流程名称<input id="recipe-name" v-model="draft.name" maxlength="100" @input="changed"></label>
                        <label>多板执行方式<select id="execution-mode" v-model="draft.execution_mode" @change="changed">
                            <option value="serial">逐板执行</option><option value="parallel">交错执行</option>
                        </select></label>
                    </div>
                </div>
                <SamplePlateEditor :plates="draft.plates" :locations="locations" :devices="cell?.devices ?? []"
                    :plate-types="plateTypes" @change="updatePlates" />
            </section>

            <div v-show="!showSettings" class="flow-designer">
                <aside id="flow-palette" class="flow-palette" aria-label="节点库">
                    <label class="flow-search"><span class="flow-visually-hidden">搜索节点</span>
                        <input v-model="search" type="search" placeholder="搜索节点"></label>
                    <h3>流程控制</h3>
                    <div class="flow-node-list">
                        <button v-for="node in controlNodes" :key="node.id" type="button" @click="selectNode(node.id); stepList.reveal(node.id)">
                            <span class="flow-icon" :class="'flow-icon-' + node.color" aria-hidden="true">{{ node.letter }}</span>{{ node.label }}
                        </button>
                        <button v-for="node in visibleControls" :key="node.id" type="button" draggable="true"
                            :data-add-control="node.id" :aria-pressed="selectedPaletteKey === node.id" @dragstart="startPaletteDrag($event, node.id)"
                            @dragend="stepList.clearDrop()" @click="previewPaletteNode(node.id)" @dblclick="addOperation(node.id)">
                            <span class="flow-icon flow-icon-control" aria-hidden="true">{{ node.letter }}</span>{{ node.label }}
                        </button>
                    </div>
                    <h3>设备操作</h3>
                    <div id="operation-library" class="flow-node-list">
                        <button v-for="entry in visibleCatalog" :key="entry.capability" type="button" draggable="true"
                            :data-add-capability="entry.capability" :aria-pressed="selectedPaletteKey === entry.capability"
                            @dragstart="startPaletteDrag($event, entry.capability)" @dragend="stepList.clearDrop()"
                            @click="previewPaletteNode(entry.capability)" @dblclick="addOperation(entry.capability)">
                            <span class="flow-icon" :class="'flow-icon-' + appearance(entry.capability)[1]" aria-hidden="true">{{ appearance(entry.capability)[0] }}</span>{{ entry.label }}
                        </button>
                        <p v-if="!visibleCatalog.length" class="muted">没有匹配的节点</p>
                    </div>
                    <template v-if="customActions.length">
                        <h3>自定义动作</h3>
                        <div class="flow-node-list">
                            <button v-for="action in visibleCustomActions" :id="action.id" :key="action.id" type="button" draggable="true"
                                :aria-pressed="selectedPaletteKey === action.id" @click="previewPaletteNode(action.id)"
                                @dblclick="addOperation(action.id)" @dragstart="startPaletteDrag($event, action.id)" @dragend="stepList.clearDrop()">
                                <span class="flow-icon" :class="'flow-icon-' + appearance(action.capability)[1]" aria-hidden="true">{{ appearance(action.capability)[0] }}</span>
                                <span class="flow-action-name">{{ action.name }}</span>
                            </button>
                        </div>
                    </template>
                    <button type="button" class="flow-add-action" aria-label="手动添加动作" title="手动添加动作"
                        @click="openManualAction"><span aria-hidden="true">＋</span></button>
                </aside>

                <WorkflowStepList ref="stepList" :operations="draft.operations" :selected="selectedNode" :working="working"
                    :step-label="stepLabel" :device-label="deviceLabel" @select="selectNode" @add="addOperation" @reorder="reorder" @action="editOperation" />

                <aside id="flow-properties" class="flow-properties" aria-labelledby="flow-node-properties">
                    <h2 id="flow-node-properties" class="flow-property-title">节点属性</h2>
                    <div class="flow-property-body">
                        <template v-if="selectedOperation">
                            <h3>{{ stepLabel(selectedOperation) }}</h3>
                            <p v-if="palettePreview" class="flow-step-reference">节点预览 · 双击或拖入执行步骤后可编辑</p>
                            <p v-else class="flow-step-reference">第 {{ selectedIndex + 1 }} 步 · {{ selectedOperation.id }}</p>
                            <p v-if="selectedOperation.enabled === false" class="flow-property-hint">此节点已禁用。</p>
                            <fieldset v-if="selectedOperation.control" :key="selectedOperation.id" class="flow-fields flow-node-fields" :disabled="Boolean(palettePreview)">
                                <template v-if="selectedOperation.condition">
                                    <label>条件来源<select :value="selectedOperation.condition.field" data-control-field="field"
                                        @change="setConditionField(selectedOperation, $event.target.value)">
                                        <option v-for="[field, title] in conditionFields" :key="field" :value="field">{{ title }}</option>
                                    </select></label>
                                    <label>比较方式<select v-model="selectedOperation.condition.operator" data-control-field="operator" @change="changed">
                                        <option v-for="[value, title] in (selectedOperation.condition.field === 'iteration' ? comparisons : comparisons.slice(0, 2))" :key="value" :value="value">{{ title }}</option>
                                    </select></label>
                                    <label v-if="selectedOperation.condition.field === 'iteration'">比较值<input v-model.number="selectedOperation.condition.value" data-control-field="value" type="number" min="0" max="50" step="1" @input="changed"></label>
                                    <label v-else>比较值<input v-model="selectedOperation.condition.value" data-control-field="value" maxlength="200" @input="changed"></label>
                                </template>
                                <template v-if="loopControls.has(selectedOperation.control)">
                                    <label>最大循环次数<input v-model.number="selectedOperation.max_iterations" data-control-field="max-iterations" type="number" min="1" max="50" step="1" @input="changed"></label>
                                    <p class="flow-property-hint">{{ selectedOperation.control === 'while' ? '每轮执行前检查条件。' : '先执行一次，再检查是否继续。' }}轮次从 1 开始。</p>
                                </template>
                                <p v-else-if="closingControls.has(selectedOperation.control)" class="flow-property-hint">此节点标记控制块的结束位置。</p>
                            </fieldset>
                            <WorkflowActionFields v-else :key="selectedOperation.id" :action="selectedOperation"
                                :catalog="catalog" :workcell="cell" :devices="devices" :locations="locations"
                                :disabled="Boolean(palettePreview)" @change="updateAction" @bind="bindCustomAction" />
                        </template>
                        <template v-else-if="selectedNode">
                            <h3>{{ selectedNode === startId ? '开始' : '结束' }}</h3>
                            <p class="muted">{{ selectedNode === startId ? '创建批次后从样品板的初始位置开始执行。' : '流程结束时核对最终板位。如需移板，请在结束前添加机械臂转运。' }}</p>
                            <button type="button" @click="emit('navigate', 'flow-settings')">配置样品板</button>
                        </template>
                        <p v-else class="flow-property-hint">选择执行步骤，配置设备参数或控制条件。</p>
                    </div>
                </aside>
            </div>

            <dialog ref="manualActionDialog" aria-labelledby="manual-action-title" @cancel.prevent="!savingAction && closeManualAction()">
                <form v-if="manualAction" novalidate @submit.prevent="saveManualAction">
                    <h2 id="manual-action-title">手动添加动作</h2>
                    <WorkflowActionFields :action="manualAction" :catalog="catalog" :workcell="cell" :devices="devices" :locations="locations"
                        :disabled="savingAction" creating @change="updateManualAction" @bind="bindManualAction" />
                    <p v-if="manualActionError" class="notice error" role="alert">{{ manualActionError }}</p>
                    <div class="dialog-actions">
                        <button type="button" :disabled="savingAction" @click="closeManualAction">取消</button>
                        <button type="submit" class="primary" :disabled="savingAction || !manualAction.name.trim()">{{ savingAction ? '正在校验…' : '保存动作' }}</button>
                    </div>
                </form>
            </dialog>
            <dialog id="flow-preview-dialog" ref="previewDialog" class="flow-preview-dialog">
                <div class="flow-dialog-title"><h2>仿真预览</h2><button id="close-flow-preview" type="button" @click="previewDialog.close()">关闭</button></div>
                <p class="muted">{{ previewSummary }}</p>
                <div id="recipe-preview"><PreviewTimeline v-if="preview" :report="preview" :devices="cell.devices" :operation-label="label" /></div>
            </dialog>
            <dialog ref="clearDialog" aria-labelledby="flow-clear-title">
                <h2 id="flow-clear-title">清空执行步骤</h2>
                <p class="muted">清除当前草稿中的设备步骤，已保存模板可重新加载。</p>
                <div class="dialog-actions"><button type="button" @click="clearDialog.close()">返回</button>
                    <button id="clear-steps-confirm" type="button" class="danger" @click="clearSteps">清空步骤</button></div>
            </dialog>
            <dialog ref="templateDialog" id="template-action-dialog" aria-labelledby="template-action-title">
                <form v-if="templateAction" @submit.prevent="manageTemplate">
                    <h2 id="template-action-title">{{ templateTitles[templateAction.mode] }}</h2>
                    <p class="muted">{{ templateAction.recipe.name }} · v{{ templateAction.recipe.version }}</p>
                    <p v-if="templateError" class="notice error" role="alert">{{ templateError }}</p>
                    <template v-if="templateAction.mode === 'delete'">
                        <label>删除范围<select v-model="deleteScope" id="template-delete-scope">
                            <option value="version">仅删除所选版本</option><option value="template">删除该模板的全部版本</option>
                        </select></label>
                        <p class="muted">此操作从模板库移除所选版本。批次记录仍可在历史中查看。</p>
                    </template>
                    <template v-else>
                        <label>模板名称<input id="template-name-input" v-model="templateName" required maxlength="100"></label>
                        <p v-if="templateAction.mode === 'rename'" class="muted">使用最新版本的步骤保存一个新版本。</p>
                    </template>
                    <div class="dialog-actions">
                        <button type="button" @click="templateDialog.close()">返回</button>
                        <button id="template-action-confirm" type="submit" :class="templateAction.mode === 'delete' ? 'danger' : 'primary'">{{ templateAction.mode === 'delete' ? '确认删除' : '保存' }}</button>
                    </div>
                </form>
            </dialog>
        </fieldset>
    </section>
</template>
