<script setup>
import { computed } from 'vue';
import { deviceLabels } from '../utils/labels.js';

const props = defineProps({ report: Object, devices: Array, operationLabel: Function });
const deviceLabel = computed(() => deviceLabels(props.devices));
const duration = computed(() => Math.max(1, props.report.summary.duration_s));
const rows = computed(() => [...props.report.timeline].sort((a, b) => a.started - b.started));
const steps = computed(() => new Map(props.report.workflow.steps.map(step => [step.id, step])));
const lanes = computed(() => {
    const plateIndices = new Map(props.report.workflow.plates.map((plate, index) => [plate.id, index]));
    return props.devices.map(device => ({
        id: device.id,
        bars: rows.value.filter(row => row.device_id === device.id).map(row => ({
            ...row,
            purple: plateIndices.get(row.plate_id) % 2 === 1,
            style: { left: row.started / duration.value * 100 + '%', width: (row.ended - row.started) / duration.value * 100 + '%' }
        }))
    })).filter(lane => lane.bars.length);
});
function position(step) {
    return step.kind === 'transport' ? step.source + ' → ' + step.target : step.location;
}
</script>

<template>
    <div class="preview-timeline">
        <div class="time-axis"><div></div><div class="axis-track"><span v-for="i in 5" :key="i">{{ Math.round(duration * (i - 1) / 4) }}s</span></div></div>
        <div v-for="lane in lanes" :key="lane.id" class="lane">
            <span class="lane-label">{{ deviceLabel(lane.id) }}</span><div class="lane-track">
                <div v-for="bar in lane.bars" :key="bar.step_id" class="bar" :class="{ purple: bar.purple }" :style="bar.style"
                    :title="bar.step_id + ' · ' + bar.started + '–' + bar.ended + 's'"></div>
            </div>
        </div>
    </div>
    <details class="preview-route"><summary>查看仿真执行步骤</summary>
        <div class="table-scroll"><table><thead><tr><th>样品板</th><th>动作</th><th>设备</th><th>位置</th><th>预计区间</th></tr></thead>
            <tbody><tr v-for="row in rows" :key="row.step_id">
                <td>{{ row.plate_id }}</td><td>{{ steps.get(row.step_id).kind === 'transport' ? '转运' : operationLabel(steps.get(row.step_id).capability) }}</td>
                <td>{{ deviceLabel(row.device_id) }}</td><td>{{ position(steps.get(row.step_id)) }}</td><td>{{ row.started }}–{{ row.ended }}s</td>
            </tr></tbody>
        </table></div>
    </details>
</template>
