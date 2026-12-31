<script setup>
import { computed, nextTick, ref, watch } from 'vue';
import { stateLabel } from '../utils/labels.js';

const props = defineProps({ state: Object, report: Object, devices: Array });
const dialog = ref(null);
const scroller = ref(null);
const selected = ref(null);
const expanded = ref(new Set());
const zoomLevels = [1, 1.5, 2, 3, 4];
const zoomIndex = ref(0);
const zoom = computed(() => zoomLevels[zoomIndex.value]);
const follow = ref(false);
const palette = ['#2466bd', '#078478', '#b66416', '#7752bb', '#b14369', '#137da0',
    '#5d842b', '#b34b37', '#4e5aa4', '#8c721d', '#993f94', '#39724d'];
const deviceColor = index => palette[index] ?? `hsl(${(index * 137.508) % 360} 61% 41%)`;
const seconds = value => Number(value.toFixed(3));
const commandState = state => state === 'blocked' ? '待核实' : stateLabel(state);

const timeline = computed(() => {
    const { state, report } = props;
    const devices = new Map();
    const records = new Map();
    if (!report && !state?.run_id) return { devices, records, plates: [], tick: 1 };
    const workflow = report ? report.workflow : state.workflow;
    const commands = report ? report.timeline : state.commands;
    const now = report ? report.summary.duration_s : state.sim_time;

    const addDevice = (id, name) => devices.set(id, { id, name, color: deviceColor(devices.size) });
    for (const device of props.devices ?? state.devices) addDevice(device.id, device.display_name ?? device.id);
    const steps = new Map(workflow.steps.map(step => [step.id, step]));
    const plates = new Map(workflow.plates.map(plate => [plate.id, { id: plate.id, bars: [], lanes: new Map() }]));
    const blockedAt = new Map((state?.events ?? []).filter(event => event.kind === 'blocked')
        .map(event => [event.body.command_id, event.sim_time]));
    const latest = commands.reduce((end, record) => Math.max(end, record.ended ?? record.started), now);
    const tick = Math.max(1, Math.ceil(latest / 5));
    const extent = 5 * tick;

    for (const command of commands) {
        const step = steps.get(command.step_id);
        const plate = plates.get(command.plate_id ?? step?.plate_id);
        if (!plate) continue;
        const deviceId = command.device_id ?? step.device_id;
        if (!devices.has(deviceId)) addDevice(deviceId, deviceId);
        const device = devices.get(deviceId);
        const end = command.ended ?? (command.state === 'blocked' ? blockedAt.get(command.id) : null) ?? now;
        const status = report ? '预计执行' : commandState(command.state);
        const label = `${device.name} · ${command.step_id} · ${seconds(command.started)}–${seconds(end)} 秒 · ${status}`;
        const bar = { id: command.id ?? command.step_id, command, device, plate: plate.id, label, status, style: {
            '--execution-color': device.color,
            '--execution-start': `${command.started / extent * 100}%`,
            '--execution-width': `${Math.max(0, end - command.started) / extent * 100}%`,
        } };
        records.set(bar.id, bar);
        plate.bars.push(bar);
        if (!plate.lanes.has(device.id)) plate.lanes.set(device.id, { device, bars: [] });
        plate.lanes.get(device.id).bars.push(bar);
    }
    return { devices, records, plates: [...plates.values()], tick };
});

const rows = computed(() => timeline.value.plates.flatMap(plate => {
    const summary = { key: `plate:${plate.id}`, plate: plate.id, label: plate.id, bars: plate.bars, summary: true };
    if (!expanded.value.has(plate.id)) return [summary];
    return [summary, ...Array.from(plate.lanes.values(), ({ device, bars }) => ({
        key: `device:${plate.id}:${device.id}`, plate: plate.id, label: device.name, bars, deviceId: device.id,
    }))];
}));
const expandable = computed(() => timeline.value.plates.filter(plate => plate.lanes.size).map(plate => plate.id));
const allExpanded = computed(() => expandable.value.length > 0 && expandable.value.every(id => expanded.value.has(id)));
const detail = computed(() => timeline.value.records.get(selected.value));

function togglePlate(id) {
    if (expanded.value.has(id)) expanded.value.delete(id);
    else expanded.value.add(id);
}

function toggleAll() {
    expanded.value = new Set(allExpanded.value ? [] : expandable.value);
}

async function open(id) {
    selected.value = id;
    await nextTick();
    dialog.value.showModal();
}

watch(() => props.state?.run_id, () => {
    expanded.value.clear();
    if (!follow.value && scroller.value) scroller.value.scrollLeft = 0;
});
watch([() => props.state?.sim_time, zoom, follow], async () => {
    if (!follow.value) return;
    await nextTick();
    if (scroller.value) scroller.value.scrollLeft = scroller.value.scrollWidth;
});
</script>

<template>
    <div>
        <p class="muted">{{ report ? '预计虚拟时间 · 点击时间条查看步骤计划' : '虚拟时间 · 点击时间条查看步骤记录' }}</p>
        <template v-if="rows.length">
            <div id="execution-device-legend" class="execution-device-legend" aria-label="设备颜色图例">
                <span v-for="device in timeline.devices.values()" :key="device.id" :data-device-id="device.id"
                    :style="{ '--execution-color': device.color }">
                    <i class="execution-device-dot" aria-hidden="true"></i>{{ device.name }}
                </span>
            </div>
            <div class="execution-controls">
                <span class="muted" data-execution-zoom>{{ zoom }}×</span>
                <button type="button" :disabled="zoomIndex === 0" @click="zoomIndex--">缩小</button>
                <button type="button" :disabled="zoomIndex === zoomLevels.length - 1" @click="zoomIndex++">放大</button>
                <button type="button" :disabled="!expandable.length" @click="toggleAll">{{ allExpanded ? '全部折叠' : '全部展开' }}</button>
                <label class="execution-follow"><input v-model="follow" type="checkbox">自动跟随</label>
            </div>
        </template>
        <div id="timeline" ref="scroller" class="execution-timeline" :style="{ '--execution-zoom': zoom }">
            <div v-if="rows.length" class="execution-gantt">
                <div class="execution-axis">
                    <strong class="execution-label">样品板</strong>
                    <div class="execution-ticks" aria-label="虚拟时间">
                        <span v-for="index in 6" :key="index" class="execution-tick" :style="{ left: `${(index - 1) * 20}%` }">
                            {{ (index - 1) * timeline.tick }} 秒
                        </span>
                    </div>
                </div>
                <div v-for="row in rows" :key="row.key" class="execution-row" :class="{ 'execution-device-row': !row.summary }"
                    :data-plate-id="row.plate" :data-device-lane="row.deviceId">
                    <button v-if="row.summary" type="button" class="execution-label execution-plate" :title="row.label"
                        :aria-expanded="expanded.has(row.plate)" :disabled="!row.bars.length" @click="togglePlate(row.plate)">{{ row.label }}</button>
                    <span v-else class="execution-label" :title="row.label">{{ row.label }}</span>
                    <div class="execution-track">
                        <button v-for="bar in row.bars" :key="bar.id" type="button" class="execution-bar"
                            :class="{ 'execution-bar-uncertain': ['blocked', 'not_started'].includes(bar.command.state) }"
                            :style="bar.style" :data-device-id="bar.device.id" :title="bar.label" :aria-label="bar.label"
                            @click="open(bar.id)"></button>
                    </div>
                </div>
            </div>
            <div v-else class="empty">创建批次后显示各样品板的设备执行时间。</div>
        </div>

        <dialog id="execution-timeline-detail" ref="dialog" aria-labelledby="execution-timeline-title">
            <div class="card-title">
                <h2 id="execution-timeline-title">{{ detail ? `${detail.plate} · ${detail.device.name}` : '执行记录' }}</h2>
                <button type="button" @click="dialog.close()">关闭</button>
            </div>
            <div v-if="detail" class="table-scroll">
                <table>
                    <thead><tr><th>步骤</th><th>开始（秒）</th><th>结束（秒）</th><th>状态</th><th>尝试</th></tr></thead>
                    <tbody><tr>
                        <td><code>{{ detail.command.step_id }}</code></td><td>{{ seconds(detail.command.started) }}</td>
                        <td>{{ detail.command.ended == null ? '—' : seconds(detail.command.ended) }}</td>
                        <td>{{ detail.status }}</td><td>{{ detail.command.attempt ?? '—' }}</td>
                    </tr></tbody>
                </table>
            </div>
        </dialog>
    </div>
</template>

<style scoped>
.execution-device-legend, .execution-controls { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 14px; }
.execution-device-legend { margin: 12px 0; color: var(--muted); font-size: 12px; }
.execution-device-legend span { display: inline-flex; align-items: center; gap: 5px; }
.execution-device-dot { width: 8px; height: 8px; border-radius: 50%; background-color: var(--execution-color); }
.execution-controls { justify-content: flex-end; gap: 6px 8px; margin-bottom: 7px; }
.execution-controls button { padding: 3px 9px; font-size: 12px; }
.execution-follow { display: inline-flex; align-items: center; gap: 5px; color: var(--muted); font-size: 12px; }
.execution-timeline { max-height: min(62dvh, 560px); overflow: auto; }
.execution-gantt { width: calc(var(--execution-zoom) * 100%); min-width: calc(var(--execution-zoom) * 640px); }
.execution-axis, .execution-row { display: grid; grid-template-columns: 112px minmax(0, 1fr); }
.execution-axis { position: sticky; top: 0; z-index: 3; background: #fff; }
.execution-label {
    position: sticky; left: 0; z-index: 2; min-width: 0; overflow: hidden; text-overflow: ellipsis;
    white-space: nowrap; text-align: left; padding: 7px 8px; background: #f8fafb;
    border: 0; border-bottom: 1px solid var(--line); border-radius: 0; font-size: 12px;
}
.execution-plate::before { display: inline-block; width: 12px; margin-right: 3px; content: '›'; }
.execution-plate[aria-expanded='true']::before { transform: rotate(90deg); }
.execution-plate:disabled::before { content: ''; }
.execution-axis .execution-label { z-index: 4; }
.execution-ticks { position: relative; min-height: 32px; }
.execution-tick { position: absolute; top: 7px; transform: translateX(-50%); color: var(--muted); font-size: 11px; white-space: nowrap; }
.execution-tick:first-child { transform: none; }
.execution-tick:last-child { transform: translateX(-100%); }
.execution-track {
    position: relative; min-height: 36px; border-bottom: 1px solid var(--line);
    background-image: linear-gradient(to right, var(--line) 1px, transparent 1px); background-size: 20% 100%;
}
.execution-device-row .execution-label { padding-left: 23px; color: var(--muted); }
.execution-device-row .execution-track { background-color: #f8fafb; min-height: 31px; }
.execution-bar {
    position: absolute; top: 6px; left: min(var(--execution-start), calc(100% - 3px)); width: max(3px, var(--execution-width));
    height: 23px; padding: 0; border: 1px solid #fff; border-radius: 4px; background-color: var(--execution-color);
}
.execution-device-row .execution-bar { height: 18px; }
.execution-bar-uncertain { background-image: repeating-linear-gradient(135deg, transparent 0 4px, #ffffff6b 4px 8px); }
.execution-bar:hover:not(:disabled) { background-color: var(--execution-color); border-color: var(--ink); }
#execution-timeline-detail { width: min(740px, calc(100vw - 28px)); }
</style>
