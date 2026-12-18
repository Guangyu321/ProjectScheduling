import { request } from './client.js';

const devices = '/api/v1/devices';
const devicePath = id => devices + '/' + encodeURIComponent(id);

export const fetchDevice = id => request(devicePath(id));
export const fetchDebugOptions = id => request(devicePath(id) + '/debug');
export const runDeviceDemo = (id, body) => request(devicePath(id) + '/debug', body);

// 由 useStation.act 统一提交会改变工作站状态的操作。
export const availabilityPath = id => devicePath(id) + '/availability';
export function configurationPath(mode, id) {
    if (mode === 'create') return devices;
    return devicePath(id) + (mode === 'delete' ? '/delete' : '/configuration');
}
