export const displayId = id => /^[a-f0-9]{8}-[a-f0-9-]{27}$/i.test(id) ? id.slice(0, 8) : id;

export function deviceLabels(devices = []) {
    const names = new Map(devices.map(device => [device.id, device.display_name]));
    return id => names.get(id) ?? id;
}
const stateNames = {
    empty: '未开始', running: '运行中', pausing: '暂停中', paused: '已暂停',
    cancelling: '取消中', cancelled: '已取消', succeeded: '已完成', partial: '部分完成', blocked: '等待核实',
    pending: '等待执行', dispatching: '派发中', reconciling: '核实中', idle: '空闲',
    busy: '占用中', unknown: '状态未知', fault: '故障', offline: '离线',
    not_started: '确认未执行', continued: '报错后继续', skipped: '已跳过', abandoned: '已放弃', waiting: '等待执行', ready: '可派发'
};
export const stateLabel = state => Object.hasOwn(stateNames, state) ? stateNames[state] : state;
export const scenarios = { normal: '正常流程', lost_ack: '回执丢失', unknown: '结果未知' };

export function downloadJson(value, filename) {
    const blob = new Blob([JSON.stringify(value, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = filename;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 5000);
}
