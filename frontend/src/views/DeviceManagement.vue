<script setup>
import { computed, ref } from 'vue';
import { stateLabel } from '../utils/labels.js';
import { fetchDevice } from '../api/devices.js';
import DeviceConfigDialog from '../components/DeviceConfigDialog.vue';

const props = defineProps({ state: Object, busy: Boolean, connected: Boolean, catalog: Array, profiles: Array, fixedDevice: String,
    actor: Function, act: Function, notify: Function });
defineEmits(['refresh', 'set-availability', 'open-debug']);

const query = ref('');
const filter = ref('all');
const editor = ref(null);
const reading = ref(false);
const canConfigure = computed(() => props.connected && !props.busy && !reading.value &&
    !props.state?.batch_group?.some(batch => !['succeeded', 'partial', 'cancelled'].includes(batch.state)) &&
    ['empty', 'succeeded', 'partial', 'cancelled'].includes(props.state?.state) && !props.state.locks.length);
const statusLabels = { idle: '在线', busy: '运行中', disabled: '已下线' };
const kinds = computed(() => new Map(props.catalog.map(entry => [entry.kind, entry])));
const model = device => kinds.value.get(device.kind);
const statusName = status => statusLabels[status] ?? stateLabel(status);
const slots = computed(() => {
    const grouped = new Map();
    for (const location of props.state?.locations ?? []) {
        const list = grouped.get(location.device_id) ?? [];
        list.push(location.id);
        grouped.set(location.device_id, list);
    }
    return grouped;
});
const deviceTime = computed(() => {
    const definitions = new Map(props.state?.workflow?.steps.map(step => [step.id, step.device_id]));
    const totals = new Map();
    const now = props.state?.sim_time ?? 0;
    for (const command of props.state?.commands ?? []) {
        if (!['succeeded', 'running'].includes(command.state)) continue;
        const id = definitions.get(command.step_id);
        const duration = Math.max(0, (command.ended ?? now) - command.started);
        totals.set(id, (totals.get(id) ?? 0) + duration);
    }
    return totals;
});
const devices = computed(() => props.state?.devices ?? []);
const visible = computed(() => {
    const term = query.value.trim().toLowerCase();
    return devices.value.filter(device => (filter.value === 'all' || device.status === filter.value) &&
        [device.display_name, device.id, model(device)?.category, model(device)?.model, device.kind, device.physical_location, ...device.capabilities,
            ...(device.custom_actions ?? []).map(action => action.name),
            ...(slots.value.get(device.id) ?? [])].some(value => value?.toLowerCase().includes(term)));
});

async function openDevice(mode, id) {
    if (reading.value) return;
    reading.value = true;
    try { await editor.value.open(mode, await fetchDevice(id)); }
    catch (error) { props.notify(error.message, true); }
    finally { reading.value = false; }
}

function saved(mode) {
    if (mode === 'create') {
        query.value = '';
        filter.value = 'all';
    }
}

function utilization(device) {
    const time = props.state?.sim_time ?? 0;
    return time ? Math.min(100, Math.round(100 * (deviceTime.value.get(device.id) ?? 0) / time)) : 0;
}
</script>

<template>
    <div class="device-toolbar">
        <button id="refresh-devices" :disabled="busy" @click="$emit('refresh')">刷新状态</button>
        <select v-model="filter" aria-label="筛选设备状态">
            <option value="all">全部设备</option>
            <option v-for="status in ['idle', 'busy', 'disabled', 'offline', 'fault', 'unknown']" :key="status" :value="status">
                {{ statusName(status) }}
            </option>
        </select>
        <input v-model="query" aria-label="搜索设备" placeholder="搜索名称、型号、分类或能力">
        <button id="add-device" class="primary" :disabled="!canConfigure || !profiles.length"
            @click="editor.open('create', { workcell_revision: state.workcell_revision })">＋ 添加设备</button>
        <span class="muted device-count">{{ visible.length }} / {{ devices.length }} 台设备 · 模拟模式</span>
    </div>

    <div class="card device-management">
        <div class="table-scroll">
            <table id="device-table" aria-label="设备与能力">
                <thead><tr>
                    <th scope="col">设备名称</th><th scope="col">类型 / 能力</th><th scope="col">状态</th>
                    <th scope="col">协议 / 驱动</th><th scope="col">位置 / 板位</th><th scope="col">当前任务</th>
                    <th scope="col">批次利用率</th><th scope="col">操作</th>
                </tr></thead>
                <tbody>
                    <tr v-for="device in visible" :key="device.id" :data-device-id="device.id">
                        <th scope="row">
                            <button class="device-debug-link" type="button"
                                @click="$emit('open-debug', device.id, $event.currentTarget)">
                                <strong>{{ device.display_name ?? device.id }}</strong><code>{{ device.id }}</code>
                            </button>
                        </th>
                        <td>
                            <span v-if="model(device)" class="flow-icon" :class="'flow-icon-' + model(device).tone"
                                aria-hidden="true">{{ model(device).icon }}</span>
                            {{ model(device)?.category ?? device.kind }}
                            <small>{{ device.capabilities.join(' · ') }}</small>
                        </td>
                        <td><span class="device-status" :data-status="device.status">{{ statusName(device.status) }}</span></td>
                        <td>{{ device.protocol || '本地模拟' }}<small>{{ device.driver }}</small></td>
                        <td class="device-break" :title="slots.get(device.id)?.join('、')">
                            {{ device.physical_location || slots.get(device.id)?.join('、') || '—' }}
                        </td>
                        <td class="device-break">{{ device.current_step || (device.status === 'idle' ? '空闲' : '—') }}</td>
                        <td><div class="device-utilization">
                            <progress :value="utilization(device)" max="100" aria-label="当前批次设备利用率"></progress>
                            <span>{{ utilization(device) }}%</span>
                        </div></td>
                        <td><div class="device-actions">
                            <button type="button" :disabled="!connected || reading" @click="openDevice('view', device.id)">详情</button>
                            <button type="button" :disabled="!canConfigure" @click="openDevice('edit', device.id)">修改</button>
                            <button v-if="['idle', 'busy', 'disabled'].includes(device.status)"
                                :disabled="busy || !connected || device.status === 'busy'"
                                :aria-label="(device.enabled ? '下线 ' : '上线 ') + device.display_name"
                                :title="device.status === 'busy' ? '等当前任务结束后可下线' : undefined"
                                @click="$emit('set-availability', device.id, !device.enabled)">
                                {{ device.enabled ? '下线' : '上线' }}
                            </button>
                            <span v-else class="muted">待恢复</span>
                            <button v-if="device.id !== fixedDevice" type="button" class="danger" :disabled="!canConfigure"
                                @click="openDevice('delete', device.id)">删除</button>
                        </div></td>
                    </tr>
                    <tr v-if="!visible.length"><td colspan="8" class="empty">{{ devices.length ? '没有匹配的设备' : '尚未读取设备配置' }}</td></tr>
                </tbody>
            </table>
        </div>
    </div>
    <DeviceConfigDialog ref="editor" :catalog="catalog" :profiles="profiles" :actor="actor" :act="act" :busy="busy" @saved="saved" />
</template>

<style scoped>
.device-toolbar { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; margin: 20px 0 14px; }
.device-toolbar input { min-width: min(230px, 100%); }
.device-count { margin-left: auto; }
.device-management { padding: 10px; }
.device-management table { min-width: 860px; }
.device-management thead th { background: var(--paper); font-weight: 650; }
.device-management tbody :is(td, th) { vertical-align: middle; }
.device-management tbody th { background: transparent; color: var(--ink); }
.device-management tbody tr:hover { background: var(--paper); }
.device-management :is(code, small) { display: block; color: var(--muted); font-size: 11px; }
.device-management button { padding: 4px 11px; }
.device-management .device-debug-link { padding: 0; border: 0; background: transparent; text-align: left; color: var(--accent); }
.device-debug-link strong { text-decoration: underline; text-underline-offset: 3px; }
.device-actions { display: flex; flex-wrap: wrap; gap: 5px; min-width: 108px; }
.device-actions button { padding: 3px 8px; }
.device-break { white-space: normal; overflow-wrap: anywhere; max-width: 190px; }
.device-status { display: inline-flex; align-items: center; gap: 6px; padding: 2px 9px; border-radius: 20px; background: #eff2f5; color: #536575; }
.device-status::before { content: ''; width: 6px; height: 6px; border-radius: 50%; background: currentColor; }
.device-status[data-status='idle'] { background: #e2f4e9; color: #167043; }
.device-status[data-status='busy'] { background: #e6effe; color: #245daf; }
.device-status[data-status='fault'] { background: #f9e6e6; color: #a23232; }
.device-status[data-status='unknown'] { background: #fff1d9; color: #87570f; }
.device-utilization { display: flex; align-items: center; gap: 7px; }
.device-utilization progress { width: 56px; height: 8px; accent-color: var(--accent); }
</style>
