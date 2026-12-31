<script setup>
import { computed } from 'vue';
import { deviceLabels, stateLabel } from '../utils/labels.js';

const props = defineProps({ state: Object, report: Object, devices: Array, catalog: Array });
const deviceLabel = computed(() => deviceLabels(props.devices ?? props.state?.devices));
const operations = computed(() => new Map(props.catalog?.map(item => [item.capability, item.label])));
const waitReasons = {
    dependencies: '等待前置步骤', devices: '设备未就绪', resources: '等待资源释放',
    gripper_occupied: '机械臂夹具占用', position_unknown: '板位待核实', source_position: '样品板未到源板位',
    stack_queue: '等待堆栈前一块板出板',
    target_occupied: '目标板位占用', run_paused: '批次已暂停', run_pausing: '批次暂停中',
    run_blocked: '批次等待核实', run_cancelling: '批次取消中', run_error: '执行服务已停留'
};
const dateFormat = new Intl.DateTimeFormat('zh-CN', {
    year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', second: '2-digit', fractionalSecondDigits: 3, hourCycle: 'h23'
});
const timestamps = computed(() => {
    const byStep = new Map();
    for (const event of props.state?.events ?? []) {
        if (event.kind === 'command_intent') byStep.set(event.subject, { start: event.utc });
        if (event.kind === 'step_succeeded') byStep.set(event.subject, { ...byStep.get(event.subject), end: event.utc });
    }
    return byStep;
});
const rows = computed(() => {
    const { report, state } = props;
    const workflow = report?.workflow ?? state?.workflow;
    const steps = new Map(workflow?.steps.map(step => [step.id, step]));
    const entries = report ? [...report.timeline].sort((a, b) => a.started - b.started) : state?.schedule ?? [];
    return entries.map(entry => {
        const id = entry.step_id ?? entry.id;
        const step = steps.get(id) ?? {};
        const transfer = step.kind === 'transport';
        const start = report ? entry.started : entry.planned_start_s;
        const end = report ? entry.ended : entry.planned_end_s;
        const waiting = entry.waiting_for ?? [];
        return {
            id, times: timestamps.value.get(id),
            location: transfer ? step.source + ' → ' + step.target : step.location,
            plate: entry.plate_id ?? step.plate_id,
            device: deviceLabel.value(entry.device_id ?? step.device_id),
            action: transfer ? '转运' : operations.value.get(step.capability) ?? step.capability,
            status: report ? '预计执行' : stateLabel(entry.status),
            estimate: start != null && end != null ? `${start}–${end} 秒`
                : step.estimated_duration_s != null ? `时长 ${step.estimated_duration_s} 秒` : '—',
            reason: waitReasons[entry.reason] ?? entry.reason,
            waiting: (entry.reason === 'devices' ? waiting.map(deviceLabel.value) : waiting).join('、')
        };
    });
});
</script>

<template>
    <div class="table-scroll overview-schedule-scroll" tabindex="0" role="region" :aria-label="report ? '仿真执行步骤表' : '步骤调度表'">
        <table>
            <thead><tr>
                <th>步骤</th><th title="操作台本地派发时间">开始时间</th><th title="操作台本地完成时间">完成时间</th>
                <th>位置</th><th>样品板</th><th>设备</th><th>动作</th><th>状态</th>
                <th title="批次内预计虚拟时间区间，缺少区间时显示预计时长">预计时间</th><th>等待原因</th>
            </tr></thead>
            <tbody :id="report ? 'preview-rows' : 'schedule-rows'">
                <tr v-for="row in rows" :key="row.id">
                    <td><code>{{ row.id }}</code></td>
                    <td v-for="key in ['start', 'end']" :key="key" class="schedule-timestamp">
                        <time v-if="row.times?.[key]" :datetime="row.times[key]">{{ dateFormat.format(new Date(row.times[key])) }}</time>
                        <span v-else class="muted">—</span>
                    </td>
                    <td class="location">{{ row.location || '—' }}</td>
                    <td>{{ row.plate }}</td><td>{{ row.device }}</td><td>{{ row.action || '—' }}</td>
                    <td>{{ row.status }}</td><td>{{ row.estimate }}</td>
                    <td class="reason">{{ row.reason || '—' }}<template v-if="row.waiting"><br><small>{{ row.waiting }}</small></template></td>
                </tr>
                <tr v-if="!rows.length"><td colspan="10" class="empty">尚无排程步骤</td></tr>
            </tbody>
        </table>
    </div>
</template>

<style scoped>
.overview-schedule-scroll { max-height:min(62dvh, 560px); font-variant-numeric:tabular-nums; }
thead th { position:sticky; top:0; z-index:1; }
th, td { padding:11px 8px; }
td.location, td.reason { white-space:normal; overflow-wrap:anywhere; }
td.location { min-width:175px; }
td.reason { min-width:104px; max-width:240px; }
.schedule-timestamp { min-width:158px; }
</style>
