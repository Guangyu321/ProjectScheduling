<script setup>
import { computed } from 'vue';
import { stateLabel } from '../utils/labels.js';

const props = defineProps({ action: Object, catalog: Array, workcell: Object, devices: Array,
    locations: Array, disabled: Boolean, creating: Boolean });
const emit = defineEmits(['change', 'bind']);
const capability = computed(() => props.catalog.find(entry => entry.capability === props.action.capability));
const isTransport = computed(() => props.action.capability === 'plate.transport');
const deviceIds = computed(() => capability.value?.devices ?? []);
const devicesById = computed(() => new Map(props.workcell?.devices.map(device => [device.id, device])));
const deviceStatuses = computed(() => new Map(props.devices?.map(device => [device.id, device.status])));
const candidateId = computed(() => props.creating ? 'manual-device-candidates' : 'node-device-candidates');
const operationSlots = computed(() => props.workcell?.locations.filter(location => deviceIds.value.includes(location.device_id) &&
    (!props.action.device_id || location.device_id === props.action.device_id)) ?? []);
const autoMatchDeviceIds = computed(() => {
    const location = props.action.location;
    const owner = props.workcell?.locations.find(slot => slot.id === location)?.device_id;
    return deviceIds.value.filter(id => (!location || id === owner) && !unavailableReason(id));
});

function unavailableReason(id) {
    const status = deviceStatuses.value.get(id);
    return !status || ['idle', 'busy'].includes(status) ? '' : status === 'disabled' ? '已下线' : stateLabel(status);
}

function deviceInstanceLabel(id) {
    const device = devicesById.value.get(id);
    if (!device?.display_name) return id;
    const suffix = `-${device.number}`;
    const name = device.display_name.endsWith(suffix)
        ? device.display_name.slice(0, -suffix.length) + device.number
        : device.display_name;
    return `${name}（${id}）`;
}

function setDevice(deviceId) {
    emit('change', isTransport.value ? { device_id: deviceId } : { device_id: deviceId, location: '' });
}

function setDuration(field, input) {
    emit('change', { [field]: input.value === '' ? '' : input.valueAsNumber });
}
</script>

<template>
    <fieldset class="flow-fields flow-node-fields" :disabled="disabled">
        <label>动作名称<input :value="action.name || ''" :autofocus="creating"
            :placeholder="action.custom ? '请输入动作名称' : (capability?.label || action.capability)"
            maxlength="100" @input="emit('change', { name: $event.target.value })"></label>
        <label v-if="action.custom">执行能力<select :value="action.capability" @change="emit('bind', $event.target.value)">
            <option value="">暂未绑定</option>
            <option v-for="entry in catalog" :key="entry.capability" :value="entry.capability">{{ entry.label }}</option>
            <option v-if="action.capability && !capability" :value="action.capability" disabled>{{ action.capability }}（当前不可选）</option>
        </select></label>
        <template v-if="action.capability">
            <label>所属设备<select :value="action.device_id || ''" data-op-field="device_id"
                :aria-describedby="!action.device_id ? candidateId : undefined" @change="setDevice($event.target.value)">
                <option value="">{{ isTransport ? '工作站默认机械臂' : '按能力自动匹配' }}</option>
                <option v-for="id in deviceIds" :key="id" :value="id" :disabled="Boolean(unavailableReason(id))">
                    {{ deviceInstanceLabel(id) }}{{ unavailableReason(id) ? ' · ' + unavailableReason(id) : '' }}
                </option>
                <option v-if="action.device_id && !deviceIds.includes(action.device_id)" :value="action.device_id" disabled>
                    {{ deviceInstanceLabel(action.device_id) }}（当前不可选）
                </option>
            </select></label>
            <p v-if="!action.device_id" :id="candidateId" class="flow-property-hint">
                {{ autoMatchDeviceIds.length ? '可匹配设备 ' + autoMatchDeviceIds.map(deviceInstanceLabel).join('、') : '当前配置没有可匹配的设备' }}
            </p>
            <template v-if="isTransport">
                <label>源板位<select :value="action.source || ''" data-op-field="source" @change="emit('change', { source: $event.target.value })">
                    <option value="">使用样品板当前板位</option>
                    <option v-for="slot in locations" :key="slot.id" :value="slot.id">{{ slot.id }}</option>
                </select></label>
                <label>目标板位<select :value="action.target || ''" data-op-field="target" @change="emit('change', { target: $event.target.value })">
                    <option value="" disabled>请选择目标板位</option>
                    <option value="$next">下一设备的板位（按能力匹配）</option>
                    <option value="$final">样品板的最终板位</option>
                    <option v-for="slot in locations" :key="slot.id" :value="slot.id">{{ slot.id }}</option>
                </select></label>
            </template>
            <template v-else>
                <label>操作板位<select :value="action.location || ''" data-op-field="location" @change="emit('change', { location: $event.target.value })">
                    <option value="">自动选择兼容板位</option>
                    <option v-for="slot in operationSlots" :key="slot.id" :value="slot.id">{{ slot.id }}</option>
                </select></label>
                <p v-if="action.capability === 'identity.scan'" class="muted">身份核对使用每块样品板的条码。</p>
                <label v-else>实验方法标识<input :value="action.method_id || ''" data-op-field="method_id" maxlength="200"
                    @input="emit('change', { method_id: $event.target.value })"></label>
            </template>
            <label>预计时长（秒）<input :value="action.estimated_duration_s" data-op-field="estimated_duration_s" type="number" min="0.01" max="86400" step="any"
                @input="setDuration('estimated_duration_s', $event.target)"></label>
            <label>超时时间（秒）<input :value="action.timeout_s" data-op-field="timeout_s" type="number" min="0.01" max="86400" step="any"
                @input="setDuration('timeout_s', $event.target)"></label>
        </template>
        <p v-else class="flow-property-hint">绑定执行能力后即可配置设备和动作参数。</p>
    </fieldset>
</template>
