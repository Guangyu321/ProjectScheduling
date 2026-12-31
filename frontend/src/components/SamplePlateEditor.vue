<script setup>
import { computed, ref, watch } from 'vue';
import { capacity } from '../utils/batch.js';

const props = defineProps({ plates: Array, locations: Array, plateTypes: Array });
const emit = defineEmits(['change']);

const selected = ref(0);
const query = ref('');
const page = ref(0);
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
watch(query, () => { page.value = 0; }, { flush: 'sync' });
watch(lastPage, value => { page.value = Math.min(value, page.value); });
watch(() => props.plates.length, size => { selected.value = Math.max(0, Math.min(size - 1, selected.value)); });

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

function remove() {
    const next = props.plates.filter((_, index) => index !== selected.value);
    emit('change', next);
    const visible = matches.value.filter(row => row.index !== selected.value);
    const nearest = visible.find(row => row.index > selected.value) ?? visible.at(-1);
    if (nearest) selected.value = nearest.index > selected.value ? nearest.index - 1 : nearest.index;
    else selected.value = Math.max(0, Math.min(selected.value, next.length - 1));
}

</script>

<template>
    <details class="flow-plate-settings">
        <summary>样本板明细与起止位置（{{ plates.length }}）</summary>
        <div class="plate-layout">
            <div>
                <div class="plate-tools flow-fields">
                    <label>查询样本板<input v-model="query" type="search" placeholder="板标识、条码或板位"></label>
                </div>
                <div v-if="rows.length" class="plate-index" aria-label="样本板清单">
                    <button v-for="row in rows" :key="row.index" type="button" class="plate-index-row"
                        :aria-pressed="selected === row.index" @click="selected = row.index">
                        <strong>{{ row.item.id || '未填写板标识' }}</strong><small>{{ row.item.barcode || '未填写条码' }}</small>
                    </button>
                </div>
                <p v-else class="muted">{{ plates.length ? '没有匹配的样本板' : '尚未添加样本板' }}</p>
                <div v-if="lastPage" class="plate-pages">
                    <button type="button" :disabled="!page" @click="page--">上一页</button>
                    <span class="muted">{{ page + 1 }} / {{ lastPage + 1 }}</span>
                    <button type="button" :disabled="page >= lastPage" @click="page++">下一页</button>
                </div>
            </div>
            <div id="recipe-plates">
                <article v-if="plate" class="flow-plate-editor flow-fields">
                    <div class="flow-plate-heading"><h3>样本板 {{ selected + 1 }}</h3>
                        <button type="button" data-remove-plate :disabled="plates.length <= 1" class="danger" @click="remove">删除样本板</button></div>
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
        </div>
    </details>
</template>

<style scoped>
.plate-tools { margin: 9px 0; }
.plate-layout { display:grid; gap:20px; grid-template-columns:minmax(210px,1fr) minmax(0,2fr); clear:both; }
.flow-plate-editor { padding: 14px; grid-template-columns: repeat(2, minmax(0,1fr)); }
.flow-plate-heading, .flow-plate-editor label:nth-of-type(3) { grid-column: 1 / -1; }
.flow-plate-heading h3 { margin: 0; }
.flow-plate-settings button { padding: 6px 9px; font-size: 12px; }
@media (max-width: 900px) {
    .plate-layout, .flow-plate-editor { display:block; }
    .flow-plate-editor label { margin-top:8px; }
}
.plate-index { display: grid; gap: 3px; }
.plate-index-row { display: flex; flex-wrap: wrap; align-items: baseline; gap: 6px; text-align: left; overflow-wrap: anywhere; }
.plate-index-row[aria-pressed='true'] { background: #e6f2f4; border-color: #71b7ba; }
.plate-index-row small { color: var(--flow-muted); }
.plate-pages { display: flex; align-items: center; justify-content: space-between; margin-top: 6px; }
</style>
