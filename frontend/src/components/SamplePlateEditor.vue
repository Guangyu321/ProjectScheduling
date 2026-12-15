<script setup>
import { computed, ref, watch } from 'vue';

const props = defineProps({ plates: Array, locations: Array, devices: Array, plateTypes: Array });
const emit = defineEmits(['change']);

const details = ref(null);
const summary = ref(null);
const selected = ref(0);
const quantity = ref(1);
const query = ref('');
const page = ref(0);
const error = ref('');
const pageSize = 12;
const matchFields = ['id', 'barcode', 'type', 'initial_location', 'final_location'];
const plate = computed(() => props.plates[selected.value]);
const matches = computed(() => {
    const text = query.value.trim().toLowerCase();
    return props.plates.map((item, index) => ({ item, index })).filter(({ item }) =>
        matchFields.some(field => String(item[field] ?? '').toLowerCase().includes(text)));
});
const lastPage = computed(() => Math.max(0, Math.ceil(matches.value.length / pageSize) - 1));
const rows = computed(() => matches.value.slice(page.value * pageSize, (page.value + 1) * pageSize));
const compatible = computed(() => props.locations.filter(location => location.plate_types.includes(plate.value?.type)));
const kinds = computed(() => new Map(props.devices.map(device => [device.id, device.kind])));

watch(query, () => { page.value = 0; }, { flush: 'sync' });
watch(lastPage, value => { page.value = Math.min(value, page.value); });
watch(() => props.plates.length, size => { selected.value = Math.max(0, Math.min(size - 1, selected.value)); });

function capacity(location) {
    return location.plate_capacity === null ? Infinity : (location.plate_capacity ?? 1);
}

function locationLabel(location) {
    const size = capacity(location);
    return location.id + (size === Infinity ? ' · 多板' : size > 1 ? ` · ${size} 块` : '');
}

function update(field, value) {
    const next = [...props.plates];
    const updated = { ...next[selected.value], [field]: value };
    if (field === 'type') {
        for (const key of ['initial_location', 'final_location']) {
            if (!props.locations.some(location => location.id === updated[key] && location.plate_types.includes(value))) {
                updated[key] = '';
            }
        }
    }
    next[selected.value] = updated;
    emit('change', next);
}

function add() {
    const count = quantity.value;
    error.value = '';
    if (!Number.isSafeInteger(count) || count < 1) {
        error.value = '请输入大于零的整数。';
        return;
    }
    const next = [...props.plates];
    const ids = new Set(next.map(item => item.id));
    const barcodes = new Set(next.map(item => item.barcode));
    const type = plate.value?.type || props.plateTypes[0] || '';
    const pool = props.locations.filter(location => location.plate_types.includes(type));
    const encoder = new TextEncoder();
    let size = encoder.encode(JSON.stringify(next)).length;
    let number = next.length + 1;

    const allocate = (field, kind) => {
        const occupied = new Map();
        for (const item of next) occupied.set(item[field], (occupied.get(item[field]) ?? 0) + 1);
        const allowed = pool.filter(location => kinds.value.get(location.device_id) === kind);
        const preferred = allowed.find(location => location.id === plate.value?.[field]);
        const ordered = preferred ? [preferred, ...allowed.filter(location => location !== preferred)] : allowed;
        return () => {
            const slot = (ordered.length ? ordered : pool).find(location => (occupied.get(location.id) ?? 0) < capacity(location));
            if (!slot) return '';
            occupied.set(slot.id, (occupied.get(slot.id) ?? 0) + 1);
            return slot.id;
        };
    };
    const start = allocate('initial_location', 'stack');
    const finish = allocate('final_location', 'fridge');
    for (let i = 0; i < count; i++) {
        let id, barcode;
        do {
            const suffix = String(number++).padStart(3, '0');
            id = 'plate_' + suffix;
            barcode = 'SIM' + suffix;
        } while (ids.has(id) || barcodes.has(barcode));
        ids.add(id);
        barcodes.add(barcode);
        const entry = { id, barcode, type, initial_location: start(), final_location: finish() };
        size += encoder.encode(JSON.stringify(entry)).length + 1;
        if (size >= 1024 * 1024) {
            error.value = '本次样品板清单已超过接口的 1 MiB 提交大小。';
            return;
        }
        next.push(entry);
    }
    const addedIndex = props.plates.length;
    query.value = '';
    selected.value = addedIndex;
    emit('change', next);
    page.value = Math.floor(addedIndex / pageSize);
}

function remove() {
    const next = props.plates.filter((_, index) => index !== selected.value);
    emit('change', next);
    const visible = matches.value.filter(row => row.index !== selected.value);
    const nearest = visible.find(row => row.index > selected.value) ?? visible.at(-1);
    if (nearest) selected.value = nearest.index > selected.value ? nearest.index - 1 : nearest.index;
    else selected.value = Math.max(0, Math.min(selected.value, next.length - 1));
}

function open() {
    details.value.open = true;
    summary.value.focus();
}

defineExpose({ open });
</script>

<template>
    <details ref="details" class="flow-plate-settings">
        <summary ref="summary">样品板与起止位置（{{ plates.length }}）</summary>
        <div class="plate-tools flow-fields">
            <label>查询样品板<input v-model="query" type="search" placeholder="板标识、条码或板位"></label>
            <div class="plate-add"><label>添加数量<input v-model.number="quantity" type="number" min="1" step="1"></label>
                <button id="add-plate" type="button" @click="add">＋ 添加样品板</button></div>
            <p v-if="error" role="alert" class="flow-feedback error">{{ error }}</p>
        </div>
        <div v-if="rows.length" class="plate-index" aria-label="样品板清单">
            <button v-for="row in rows" :key="row.index" type="button" class="plate-index-row"
                :aria-pressed="selected === row.index" @click="selected = row.index">
                <strong>{{ row.item.id || '未填写板标识' }}</strong><small>{{ row.item.barcode || '未填写条码' }}</small>
            </button>
        </div>
        <p v-else class="muted">{{ plates.length ? '没有匹配的样品板' : '尚未添加样品板' }}</p>
        <div v-if="lastPage" class="plate-pages">
            <button type="button" :disabled="!page" @click="page--">上一页</button>
            <span class="muted">{{ page + 1 }} / {{ lastPage + 1 }}</span>
            <button type="button" :disabled="page >= lastPage" @click="page++">下一页</button>
        </div>
        <div id="recipe-plates">
            <article v-if="plate" class="flow-plate-editor flow-fields">
                <div class="flow-plate-heading"><h3>样品板 {{ selected + 1 }}</h3>
                    <button type="button" data-remove-plate class="danger" @click="remove">删除样品板</button></div>
                <label>板标识<input :value="plate.id" data-plate-field="id" maxlength="80" @input="update('id', $event.target.value)"></label>
                <label>条码<input :value="plate.barcode" data-plate-field="barcode" @input="update('barcode', $event.target.value)"></label>
                <label>板型<select :value="plate.type" data-plate-field="type" @change="update('type', $event.target.value)">
                    <option value="">请选择板型</option><option v-for="type in plateTypes" :key="type">{{ type }}</option>
                </select></label>
                <label v-for="[field, title] in [['initial_location', '初始位置'], ['final_location', '最终位置']]" :key="field">
                    {{ title }}<select :value="plate[field]" :data-plate-field="field" @change="update(field, $event.target.value)">
                        <option value="">请选择板位</option>
                        <option v-if="plate[field] && !compatible.some(location => location.id === plate[field])" :value="plate[field]" disabled>{{ plate[field] }}</option>
                        <option v-for="location in compatible" :key="location.id" :value="location.id">{{ locationLabel(location) }}</option>
                    </select>
                </label>
            </article>
        </div>
    </details>
</template>

<style scoped>
.plate-tools { margin: 9px 0; }
.plate-add { display: flex; gap: 6px; align-items: end; }
.plate-add label { flex: 1; }
.plate-add button { white-space: nowrap; }
.plate-index { display: grid; gap: 3px; }
.plate-index-row { display: flex; flex-wrap: wrap; align-items: baseline; gap: 6px; text-align: left; overflow-wrap: anywhere; }
.plate-index-row[aria-pressed='true'] { background: #e6f2f4; border-color: #71b7ba; }
.plate-index-row small { color: var(--flow-muted); }
.plate-pages { display: flex; align-items: center; justify-content: space-between; margin-top: 6px; }
</style>
