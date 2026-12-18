<script setup>
import { ref, watch } from 'vue';
import { useDraft } from '../composables/useDraft.js';
import { usePreview } from '../composables/usePreview.js';
import { useRecipe } from '../composables/useRecipe.js';
import { useSimulation } from '../composables/useSimulation.js';
import { useWorkflow } from '../composables/useWorkflow.js';
import { appearance, closingControls, comparisons, conditionFields, loopControls, startId } from '../utils/flow-steps.js';
import { recordKey } from '../utils/recipe.js';
import ManualActionDialog from '../components/ManualActionDialog.vue';
import PreviewTimeline from '../components/PreviewTimeline.vue';
import SamplePlateEditor from '../components/SamplePlateEditor.vue';
import WorkflowActionFields from '../components/WorkflowActionFields.vue';
import WorkflowStepList from '../components/WorkflowStepList.vue';

const props = defineProps({ bootstrap: Object, devices: Array, actor: Function, notify: Function, active: Boolean });
const emit = defineEmits(['ready', 'open-run']);
const working = ref(false);
const samplePlateEditor = ref(null);
const manualActionDialog = ref(null);

async function perform(action, onError) {
    if (working.value) return;
    working.value = true;
    try { await action(); }
    catch (error) {
        props.notify(error.message, true, error.requestId);
        await onError?.(error);
    } finally { working.value = false; }
}

const editor = useDraft(props);
const { draft, draftStatus, persist, changed, blank } = editor;
const {
    cell, deviceLabel, catalog, locations, plateTypes, actionIcon, label, stepLabel,
    selectedNode, selectedPaletteKey, selectedIndex, palettePreview, selectedOperation,
    search, visibleCatalog, visibleControls, visibleCustomActions, customActions, controlNodes,
    stepList, clearDialog, startPaletteDrag, selectNode, previewPaletteNode, addCustomAction,
    configureCustomAction, bindCustomAction, updateAction, addOperation, reorder, editOperation,
    setConditionField, updatePlates, clearSteps
} = useWorkflow(props, editor, working);
const library = useRecipe(props, editor, perform, stepLabel);
const {
    records, exampleErrors, selected, selectedTemplate, templateDialog, templateAction,
    templateTitles, templateName, templateError, deleteScope, openTemplateAction, manageTemplate,
    savedAt, load, save, runOptions
} = library;
const { simulationSearch, simulationKey, simulations, simulation, manageSimulation } =
    useSimulation(props, editor, library, perform);
const { preview, previewSummary, previewDialog, fileInput, previewDraft, importRecipe, exportRecipe } =
    usePreview(props, editor, perform);

watch(() => props.active, active => {
    if (active && draft.value) library.refreshTemplates();
});

watch(() => props.bootstrap, async bootstrap => {
    if (!bootstrap) return;
    const initial = !draft.value;
    editor.restore(bootstrap);
    if (initial) selected.value = recordKey({ recipe: draft.value });
    await library.refreshTemplates();
    emit('ready', true);
}, { immediate: true });

defineExpose({ runOptions });
</script>

<template>
    <section id="view-composer" class="view">
        <p v-if="!draft" class="card muted">工作站连接后可以编辑流程。</p>
        <fieldset v-else class="flow-editor" :disabled="working">
            <div class="flow-toolbar">
                <small v-if="draftStatus" role="status">{{ draftStatus }}</small>
                <button v-if="draftStatus.includes('未同步')" type="button" @click="persist()">重试同步</button>
                <button id="save-recipe" type="button" class="flow-primary" @click="save(false)"><span aria-hidden="true">▣</span> 保存流程</button>
                <button id="validate-recipe" type="button" @click="previewDraft(false)"><span aria-hidden="true">☑</span> 校验</button>
                <button id="run-recipe" type="button" class="flow-primary" @click="emit('open-run', '__draft')"><span aria-hidden="true">▷</span> 运行流程</button>
                <button id="preview-recipe" type="button" @click="previewDraft()"><span aria-hidden="true">↻</span> 仿真预览</button>
            </div>
            <section id="flow-settings-panel" class="flow-settings-panel" aria-label="流程设置">
                <div class="flow-settings-form">
                    <div class="flow-fields">
                        <label>已保存模板<select id="recipe-template" v-model="selected">
                            <option v-if="!records.length" value="">暂无已保存流程</option>
                            <option v-for="record in records" :key="recordKey(record)" :value="recordKey(record)">
                                {{ record.recipe.name }} · v{{ record.recipe.version }}{{ record.builtin ? '（模拟流程）' : '' }}
                            </option>
                        </select></label>
                        <p v-for="error in exampleErrors" :key="error" class="flow-feedback error" role="alert">示例未加载 · {{ error }}</p>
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
                        <div class="flow-property-actions">
                            <button id="export-recipe" type="button" @click="exportRecipe"><span aria-hidden="true">↓</span> 导出流程</button>
                            <button id="import-recipe" type="button" @click="fileInput.click()">导入流程</button>
                            <button id="clear-flow" type="button" class="flow-ghost" :disabled="!draft.operations.length" @click="clearDialog.showModal()">清空步骤</button>
                            <input id="recipe-file" ref="fileInput" type="file" accept=".json,application/json" hidden @change="importRecipe">
                        </div>
                    </div>
                    <div class="flow-fields">
                        <label>流程名称<input id="recipe-name" v-model="draft.name" maxlength="100" @input="changed"></label>
                        <label>多板执行方式<select id="execution-mode" v-model="draft.execution_mode" @change="changed">
                            <option value="serial">逐板执行</option><option value="parallel">交错执行</option>
                        </select></label>
                        <div class="simulation-library">
                            <label>模拟流程<input type="search" id="simulation-search" v-model="simulationSearch"
                                placeholder="搜索名称或编号" @input="simulationKey = ''"></label>
                            <select id="simulation-select" aria-label="选择模拟流程" v-model="simulationKey">
                                <option value="">{{ simulations.length ? '请选择模拟流程' : '无匹配流程' }}</option>
                                <option v-for="row in simulations" :key="recordKey(row)" :value="recordKey(row)">
                                    {{ row.recipe.name }} · v{{ row.recipe.version }}
                                </option>
                            </select>
                            <div class="flow-property-actions">
                                <button type="button" id="simulation-load" :disabled="!simulation" @click="manageSimulation('load')">加载</button>
                                <button type="button" id="simulation-create" @click="manageSimulation('create')">草稿另存为模拟流程</button>
                                <button type="button" id="simulation-update" :disabled="!simulation" @click="manageSimulation('update')">用草稿更新</button>
                                <button type="button" id="simulation-delete" class="danger" :disabled="!simulation" @click="manageSimulation('delete')">删除</button>
                            </div>
                        </div>
                    </div>
                </div>
                <SamplePlateEditor ref="samplePlateEditor" :plates="draft.plates" :locations="locations" :devices="cell?.devices ?? []"
                    :plate-types="plateTypes" @change="updatePlates" />
            </section>

            <div class="flow-designer">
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
                            <span class="flow-icon" :class="'flow-icon-' + appearance(entry)[1]" aria-hidden="true">{{ appearance(entry)[0] }}</span>{{ entry.label }}
                        </button>
                        <p v-if="!visibleCatalog.length" class="muted">没有匹配的节点</p>
                    </div>
                    <template v-if="customActions.length">
                        <h3>自定义动作</h3>
                        <div class="flow-node-list">
                            <button v-for="action in visibleCustomActions" :id="action.id" :key="action.id" type="button" draggable="true"
                                :aria-pressed="selectedPaletteKey === action.id" @click="previewPaletteNode(action.id)"
                                @dblclick="addOperation(action.id)" @dragstart="startPaletteDrag($event, action.id)" @dragend="stepList.clearDrop()">
                                <span class="flow-icon" :class="'flow-icon-' + actionIcon(action.capability)[1]" aria-hidden="true">{{ actionIcon(action.capability)[0] }}</span>
                                <span class="flow-action-name">{{ action.name }}</span>
                            </button>
                        </div>
                    </template>
                    <button type="button" class="flow-add-action" aria-label="手动添加动作" title="手动添加动作"
                        @click="manualActionDialog.open()"><span aria-hidden="true">＋</span></button>
                </aside>

                <WorkflowStepList ref="stepList" :operations="draft.operations" :selected="selectedNode" :working="working"
                    :action-icon="actionIcon" :step-label="stepLabel" :device-label="deviceLabel" @select="selectNode" @add="addOperation" @reorder="reorder" @action="editOperation" />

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
                            <button type="button" @click="samplePlateEditor.open()">配置样品板</button>
                        </template>
                        <p v-else class="flow-property-hint">选择执行步骤，配置设备参数或控制条件。</p>
                    </div>
                </aside>
            </div>

            <ManualActionDialog ref="manualActionDialog" :catalog="catalog" :cell="cell" :devices="devices"
                :locations="locations" :configure="configureCustomAction" @saved="addCustomAction" />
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

<style scoped>
.simulation-library { display:grid; grid-template-columns:minmax(0,1fr) minmax(0,1.4fr); align-items:end; gap:8px; }
.simulation-library select { width:100%; min-width:0; }
.simulation-library .flow-property-actions { grid-column:1 / -1; flex-wrap:wrap; }
</style>
