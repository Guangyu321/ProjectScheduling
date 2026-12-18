<script setup>
import { nextTick, ref } from 'vue';
import { saveAction } from '../api/recipes.js';
import { freshId } from '../utils/recipe.js';
import WorkflowActionFields from './WorkflowActionFields.vue';

const props = defineProps({ catalog: Array, cell: Object, devices: Array, locations: Array, configure: Function });
const emit = defineEmits(['saved']);
const manualActionDialog = ref(null);
const manualAction = ref(null);
const manualActionError = ref('');
const savingAction = ref(false);

async function open() {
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
    const configured = props.configure(manualAction.value, capability);
    if (configured) manualAction.value = configured;
    manualActionError.value = '';
}

async function saveManualAction() {
    if (savingAction.value) return;
    const step = { ...manualAction.value, name: manualAction.value.name.trim() };
    savingAction.value = true;
    manualActionError.value = '';
    try {
        const result = await saveAction(step);
        emit('saved', result.step);
        closeManualAction();
    } catch (error) {
        manualActionError.value = error.message;
    } finally {
        savingAction.value = false;
    }
}

defineExpose({ open });
</script>

<template>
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
</template>
