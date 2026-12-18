<script setup>
import { computed, nextTick, ref } from 'vue';
import {
    branchControls, closingControls, endId,
    openingControls, paletteDragType, rowDragType, startId
} from '../utils/flow-steps.js';

const props = defineProps({
    operations: Array, selected: String, working: Boolean, actionIcon: Function, stepLabel: Function, deviceLabel: Function
});
const emit = defineEmits(['select', 'add', 'reorder', 'action']);
const list = ref(null);
const dropIndex = ref(null);
const selectedIndex = computed(() => props.operations.findIndex(item => item.id === props.selected));
const selectedStep = computed(() => props.operations[selectedIndex.value]);
const rows = computed(() => {
    let depth = 0;
    return props.operations.map(item => {
        if (closingControls.has(item.control) || branchControls.has(item.control)) depth = Math.max(0, depth - 1);
        const result = {
            ...item, depth: Math.min(depth, 8),
            title: props.stepLabel(item),
            icon: item.control ? ['⋮', 'control'] : props.actionIcon(item.capability)
        };
        if (openingControls.has(item.control) || branchControls.has(item.control)) depth++;
        return result;
    });
});

function startDrag(event, id) {
    if (props.working) return event.preventDefault();
    event.dataTransfer.setData(rowDragType, id);
    event.dataTransfer.effectAllowed = 'move';
    emit('select', id);
}

function canDrop(event) {
    return !props.working && event.dataTransfer.types.some(type => type === paletteDragType || type === rowDragType);
}

function allowDrop(event, index, positioned = false) {
    if (!canDrop(event)) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = event.dataTransfer.types.includes(rowDragType) ? 'move' : 'copy';
    if (positioned) {
        const box = event.currentTarget.getBoundingClientRect();
        if (event.clientY > box.top + box.height / 2) index++;
    }
    dropIndex.value = index;
}

function drop(event, fallback) {
    if (!canDrop(event)) return;
    event.preventDefault();
    const index = dropIndex.value ?? fallback;
    const id = event.dataTransfer.getData(rowDragType);
    const key = event.dataTransfer.getData(paletteDragType);
    clearDrop();
    if (id) emit('reorder', id, index);
    else if (key) emit('add', key, index);
}

function clearDrop() { dropIndex.value = null; }

function leave(event) {
    if (!event.currentTarget.contains(event.relatedTarget)) clearDrop();
}

async function reveal(id) {
    await nextTick();
    const row = list.value?.querySelector('[data-node-id="' + CSS.escape(id) + '"]');
    row?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
}

defineExpose({ reveal, clearDrop });
</script>

<template>
    <section class="flow-list-panel" aria-label="执行步骤列表">
        <div class="flow-list-toolbar">
            <div class="flow-list-heading"><h2>执行步骤</h2><span>{{ operations.length }} 项</span></div>
            <div class="flow-list-actions">
                <button data-op-action="up" type="button" :disabled="selectedIndex <= 0" @click="emit('action', selectedIndex, 'up')">↑ 上移</button>
                <button data-op-action="down" type="button" :disabled="selectedIndex < 0 || selectedIndex === operations.length - 1" @click="emit('action', selectedIndex, 'down')">↓ 下移</button>
                <button data-op-action="toggle" type="button" :disabled="!selectedStep || closingControls.has(selectedStep.control)" @click="emit('action', selectedIndex, 'toggle')">
                    {{ selectedStep?.enabled === false ? '启用' : '禁用' }}
                </button>
                <button data-op-action="duplicate" type="button" :disabled="!selectedStep" @click="emit('action', selectedIndex, 'duplicate')">复制</button>
                <button data-op-action="remove" type="button" class="danger" :disabled="!selectedStep" @click="emit('action', selectedIndex, 'remove')">删除</button>
            </div>
        </div>
        <div id="flow-step-list" ref="list" class="flow-list-body"
            @dragover.self="allowDrop($event, operations.length)" @drop.self="drop($event, operations.length)"
            @dragleave="leave" @dragend="clearDrop">
            <div class="flow-list-columns" aria-hidden="true"><span>序号</span><span>节点</span><span>设备 / 类型</span><span>状态</span></div>
            <button type="button" class="flow-step-row flow-endpoint" :class="{ 'row-selected': selected === startId }"
                :data-node-id="startId" :aria-pressed="selected === startId"
                @click="emit('select', startId)" @dragover.stop="allowDrop($event, 0)" @drop.stop="drop($event, 0)">
                <span class="flow-row-index">—</span><span class="flow-row-item"><span class="flow-icon flow-icon-start">S</span><strong>开始</strong></span>
                <span class="flow-row-device">批次启动</span><span class="flow-row-state">固定</span>
            </button>
            <div v-if="!rows.length" class="flow-list-empty"
                @dragover.stop="allowDrop($event, 0)" @drop.stop="drop($event, 0)">双击左侧节点添加，或将节点拖到这里</div>
            <button v-for="(item, index) in rows" :key="item.id" type="button"
                class="flow-step-row operation-card" draggable="true"
                :class="{ 'row-selected': selected === item.id, 'row-disabled': item.enabled === false, 'row-drop': dropIndex === index }"
                :data-node-id="item.id" :data-control="item.control" :aria-pressed="selected === item.id"
                @click="emit('select', item.id)" @dragstart="startDrag($event, item.id)"
                @dragover.stop="allowDrop($event, index, true)" @drop.stop="drop($event, index)">
                <span class="flow-row-index">{{ index + 1 }}</span>
                <span class="flow-row-item" :style="{ '--flow-indent': item.depth }"><span class="flow-row-grip" aria-hidden="true">⠿</span>
                    <span class="flow-icon" :class="'flow-icon-' + item.icon[1]" aria-hidden="true">{{ item.icon[0] }}</span>
                    <strong class="flow-node-title">{{ item.title }}</strong></span>
                <span v-if="item.control" class="flow-row-device">流程控制</span>
                <span v-else-if="item.device_id" class="flow-row-device">{{ deviceLabel(item.device_id) }}</span>
                <span v-else class="flow-row-device">{{ item.capability ? '设备自动匹配' : '待绑定设备能力' }}</span>
                <span class="flow-row-state">{{ item.enabled === false ? '已禁用' : '启用' }}</span>
            </button>
            <button type="button" class="flow-step-row flow-endpoint" :class="{ 'row-selected': selected === endId, 'row-drop': dropIndex === operations.length }"
                :data-node-id="endId" :aria-pressed="selected === endId"
                @click="emit('select', endId)" @dragover.stop="allowDrop($event, operations.length)" @drop.stop="drop($event, operations.length)">
                <span class="flow-row-index">—</span><span class="flow-row-item"><span class="flow-icon flow-icon-end">E</span><strong>结束</strong></span>
                <span class="flow-row-device">核对最终板位</span><span class="flow-row-state">固定</span>
            </button>
        </div>
    </section>
</template>
