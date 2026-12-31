import { computed, nextTick, ref, shallowRef, watch } from 'vue';
import { deviceLabels } from '../utils/labels.js';
import { appearance, closingControls, controlLabel, controls, createControl, endId, paletteDragType, startId } from '../utils/flow-steps.js';
import { reachableLocations } from '../utils/batch.js';
import { copy } from '../utils/recipe.js';

export function useWorkflow(props, { draft, changed }, working) {
    const stepList = ref(null);
    const customActions = shallowRef([]);
    const clearDialog = ref(null);
    const selectedNode = ref(null);
    const selectedPaletteKey = ref(null);
    const search = ref('');
    const cell = computed(() => props.bootstrap?.workcell);
    const deviceLabel = computed(() => deviceLabels(cell.value?.devices));
    const catalog = computed(() => props.bootstrap?.operation_catalog ?? []);
    const locations = computed(() => cell.value ? reachableLocations(cell.value) : []);
    const operation = capability => catalog.value.find(item => item.capability === capability);
    const actionIcon = capability => appearance(operation(capability));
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

    watch(draft, (recipe, previous) => {
        if (!previous) {
            customActions.value = copy(props.bootstrap.custom_actions ?? []);
            return;
        }
        selectNode(null);
        stepList.value?.reveal(startId);
    }, { flush: 'sync' });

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

    async function addCustomAction(step) {
        customActions.value = [...customActions.value, step];
        search.value = '';
        previewPaletteNode(step.id);
        await nextTick();
        document.getElementById(step.id)?.focus();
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

    function nextStepId(original) {
        // Keep copies of copies in the same sequence. Reserve room for _copy_001.
        const base = original === undefined ? 'step' : original.replace(/_copy_\d{3,}$/, '');
        const marker = original === undefined ? '_' : '_copy_';
        const prefix = base.slice(0, 80 - marker.length - 3) + marker;
        const ids = new Set(draft.value.operations.map(row => row.id));
        let next = 1;
        for (const id of ids) {
            if (!id.startsWith(prefix)) continue;
            // Legacy step IDs have 12 hex characters, sometimes all digits.
            const suffix = id.slice(prefix.length);
            if (/^\d{3,11}$/.test(suffix)) next = Math.max(next, Number(suffix) + 1);
        }
        let id;
        do {
            const tail = marker + String(next++).padStart(3, '0');
            id = base.slice(0, 80 - tail.length) + tail;
        } while (ids.has(id));
        return id;
    }

    function addOperation(key, index = draft.value.operations.length) {
        const row = createStep(key, nextStepId());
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
            return insertStep({ ...copy(row), id: nextStepId(row.id) }, index + 1);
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

    function clearSteps() {
        draft.value.operations = [];
        selectNode(null);
        changed('clear');
        clearDialog.value.close();
    }

    return {
        cell, deviceLabel, catalog, locations, actionIcon, label, stepLabel,
        selectedNode, selectedPaletteKey, selectedIndex, palettePreview, selectedOperation,
        search, visibleCatalog, visibleControls, visibleCustomActions, customActions, controlNodes,
        stepList, clearDialog, startPaletteDrag, selectNode, previewPaletteNode, addCustomAction,
        configureCustomAction, bindCustomAction, updateAction, addOperation, reorder, editOperation,
        setConditionField, clearSteps
    };
}
