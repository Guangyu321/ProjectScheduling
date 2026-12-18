<script setup>
import { computed, nextTick, ref } from 'vue';
import { stateLabel } from '../utils/labels.js';
import { configurationPath } from '../api/devices.js';

const props = defineProps({ catalog: Array, profiles: Array, actor: Function, act: Function, busy: Boolean });
const emit = defineEmits(['saved']);
const dialog = ref(null);
const detail = ref(null);
const mode = ref('');
const error = ref('');
const form = ref({});
const modes = { create: '添加设备', view: '设备详情', edit: '修改设备', delete: '删除设备' };
const writable = computed(() => ['create', 'edit'].includes(mode.value));
const fixed = computed(() => Boolean(detail.value?.fixed));
const customModel = computed(() => form.value.kind === 'custom');
const model = computed(() => props.catalog.find(item => item.kind === form.value.kind));
const profile = computed(() => props.profiles.find(item => item.kind === form.value.kind));
const builtInCapabilities = computed(() => mode.value === 'create' ? profile.value?.capabilities ?? [] :
    detail.value?.device?.capabilities.filter(capability => !capability.startsWith('custom.')) ?? []);
const blankSlot = () => ({ point: '', reachable: true });
const blankAction = () => ({ name: '', id: '' });

function selectKind() {
    form.value.slots = profile.value?.reachable_slots?.map(reachable => ({ point: '', reachable }))
        ?? Array.from({ length: profile.value?.slot_count ?? 1 }, blankSlot);
    if (customModel.value && !form.value.custom_actions.length) form.value.custom_actions.push(blankAction());
    if (!customModel.value) form.value.custom_actions = form.value.custom_actions.filter(action => action.name || action.id);
}

async function open(action, data) {
    mode.value = action;
    detail.value = data;
    error.value = '';
    const device = data.device;
    form.value = {
        kind: device?.kind ?? props.profiles[0]?.kind ?? '', number: device?.number ?? '',
        model_name: device?.model_name ?? '', custom_actions: device?.custom_actions?.map(action => ({ ...action })) ?? [],
        physical_location: device?.physical_location ?? '', protocol: device?.protocol ?? '', state: device?.state ?? 'idle',
        slots: data.slots?.map(({ id, point, reachable }) => ({ id, point, reachable })) ?? [],
    };
    if (action === 'create') selectKind();
    await nextTick();
    dialog.value.showModal();
}

function submit() {
    if (props.busy) return;
    try {
        const fields = { actor: props.actor(), expected_revision: detail.value.workcell_revision };
        const path = configurationPath(mode.value, detail.value.device?.id);
        if (writable.value) {
            const { kind, number, model_name, custom_actions, physical_location, protocol, state, slots } = form.value;
            fields.device = { physical_location, protocol, state };
            if (number !== '') fields.device.number = number;
            if (mode.value === 'create') fields.device.kind = kind;
            if (customModel.value) fields.device.model_name = model_name;
            if (!fixed.value) Object.assign(fields.device, { slots, custom_actions });
        }
        error.value = '';
        props.act(path, fields, {
            success: () => { dialog.value.close(); emit('saved', mode.value); },
            failure: reason => { error.value = reason.message; },
        });
    } catch (reason) { error.value = reason.message; }
}

defineExpose({ open });
</script>

<template>
    <dialog ref="dialog" id="device-config-dialog" aria-labelledby="device-config-title">
        <form @submit.prevent="submit">
            <h2 id="device-config-title">{{ modes[mode] }}</h2>
            <p v-if="model && mode !== 'delete'" class="muted">
                {{ model.category }} · {{ form.model_name || model.model }} · 模板版本 {{ model.version }}
            </p>
            <template v-if="writable">
                <p v-if="mode === 'edit'" class="muted">{{ detail.device.display_name }} · {{ detail.device.id }}</p>
                <div class="form-grid">
                    <label v-if="mode === 'create'">设备型号<select v-model="form.kind" @change="selectKind" required>
                        <option v-for="profile in profiles" :key="profile.kind" :value="profile.kind">{{ profile.name }}</option>
                    </select></label>
                    <label v-if="customModel">自定义型号名称<input v-model.trim="form.model_name" maxlength="100" required
                        placeholder="例如 光学工作站"></label>
                    <label>设备编号<input v-model.number="form.number" type="number" min="1" max="9999" step="1"
                        :required="mode === 'edit'" :placeholder="mode === 'create' ? '留空自动编号' : undefined"></label>
                    <label>物理位置<input v-model="form.physical_location" maxlength="100" placeholder="例如 A区-02"></label>
                    <label>通信协议<input v-model="form.protocol" maxlength="100" placeholder="本地模拟"></label>
                    <label>配置状态<select v-model="form.state">
                        <option value="idle">正常</option><option value="offline">离线</option><option value="fault">故障</option>
                    </select></label>
                </div>
                <fieldset v-if="!fixed" class="device-slots">
                    <legend>设备能力（动作类型）</legend>
                    <p v-if="builtInCapabilities.length" class="muted">内置能力 {{ builtInCapabilities.join('、') }}</p>
                    <div v-for="(action, index) in form.custom_actions" :key="index" class="config-slot config-capability">
                        <label>动作名称<input v-model.trim="action.name" maxlength="100" required placeholder="例如 光学检查"></label>
                        <label>能力标识<input v-model.trim="action.id" maxlength="47" required placeholder="例如 optical_check"></label>
                        <button type="button" :aria-label="'移除能力 ' + (index + 1)" :disabled="customModel && form.custom_actions.length === 1"
                            @click="form.custom_actions.splice(index, 1)">移除</button>
                    </div>
                    <button type="button" @click="form.custom_actions.push(blankAction())">＋ 添加能力</button>
                </fieldset>
                <fieldset v-if="!fixed" class="device-slots">
                    <legend>板位与转运点位</legend>
                    <div v-for="(slot, index) in form.slots" :key="slot.id || index" class="config-slot">
                        <code>{{ slot.id || '新板位 ' + (index + 1) }}</code>
                        <label>点位编号<input v-model="slot.point" maxlength="100" placeholder="留空使用板位 ID"></label>
                        <label class="check slot-access"><input v-model="slot.reachable" type="checkbox">机械臂可达</label>
                        <button type="button" :disabled="form.slots.length === 1" :aria-label="'移除板位 ' + (index + 1)"
                            @click="form.slots.splice(index, 1)">移除</button>
                    </div>
                    <button id="add-device-slot" type="button" :disabled="form.slots.length >= 32" @click="form.slots.push(blankSlot())">＋ 添加板位</button>
                </fieldset>
            </template>
            <template v-else-if="mode === 'view' && detail">
                <p><strong>{{ detail.device.display_name }}</strong> <code>{{ detail.device.id }}</code></p>
                <dl class="device-detail">
                    <dt>运行状态</dt><dd>{{ { idle: '在线', disabled: '已下线', busy: '运行中' }[detail.device.status] || stateLabel(detail.device.status) }}</dd>
                    <dt>协议 / 驱动</dt><dd>{{ detail.device.protocol || '本地模拟' }} / {{ detail.device.driver }}</dd>
                    <dt>物理位置</dt><dd>{{ detail.device.physical_location || '—' }}</dd>
                    <dt>设备能力</dt><dd>{{ detail.device.capabilities.join('、') }}</dd>
                    <template v-if="detail.device.custom_actions?.length">
                        <dt>自定义动作</dt><dd>{{ detail.device.custom_actions.map(action => `${action.name}（${action.id}）`).join('、') }}</dd>
                    </template>
                    <dt>调度资源</dt><dd>{{ detail.resources.map(resource => resource.id).join('、') || '—' }}</dd>
                </dl>
                <div class="table-scroll"><table>
                    <thead><tr><th>板位 ID</th><th>转运点位</th><th>机械臂可达</th><th>板型</th></tr></thead>
                    <tbody><tr v-for="slot in detail.slots" :key="slot.id">
                        <td>{{ slot.id }}</td><td>{{ slot.point }}</td><td>{{ slot.reachable ? '是' : '否' }}</td><td>{{ slot.plate_types.join('、') }}</td>
                    </tr></tbody>
                </table></div>
            </template>
            <p v-else-if="detail">确定删除 <strong>{{ detail.device.display_name }}</strong>（{{ detail.device.id }}）？该设备的板位、转运点位和调度资源将一并移除。</p>
            <p v-if="error" class="notice error" role="alert">{{ error }}</p>
            <div class="dialog-actions">
                <button type="button" :disabled="busy" @click="dialog.close()">{{ mode === 'view' ? '关闭' : '取消' }}</button>
                <button v-if="mode !== 'view'" type="submit" :class="mode === 'delete' ? 'danger' : 'primary'" :disabled="busy">
                    {{ mode === 'delete' ? '确认删除' : '保存配置' }}
                </button>
            </div>
        </form>
    </dialog>
</template>

<style scoped>
dialog { width: min(680px, calc(100vw - 28px)); }
.device-slots { border: 1px solid var(--line); border-radius: 7px; min-width: 0; margin: 8px 0; }
.device-slots legend { padding: 0 6px; }
.config-slot { display: grid; grid-template-columns: minmax(100px, 1fr) 1fr auto auto; align-items: end; gap: 9px; margin-bottom: 10px; }
.config-slot label { display: grid; gap: 3px; font-size: 12px; }
.config-slot code, .slot-access { align-self: center; overflow-wrap: anywhere; }
.config-slot button { padding: 8px; }
.config-capability { grid-template-columns: repeat(2, minmax(0, 1fr)) auto; }
.device-detail { display: grid; grid-template-columns: auto 1fr; gap: 6px 14px; }
.device-detail dt { color: var(--muted); }
.device-detail dd { margin: 0; overflow-wrap: anywhere; }
@media (max-width: 600px) { .config-slot { grid-template-columns: 1fr 1fr; } }
</style>
