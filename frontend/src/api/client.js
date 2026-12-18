const defaultOrigin = 'http://127.0.0.1:8765';
let baseUrl;
let controlToken = '';
let desktopBase;

export async function stationSocketUrl(cursor) {
    if (location.protocol === 'labflow:') {
        desktopBase ??= await resolveBase();
    }
    const url = new URL('/api/v1/ws' + cursor, desktopBase || baseUrl);
    url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
    return url.href;
}

async function resolveBase() {
    try {
        const response = await fetch('/config.json', { cache: 'no-store' });
        if (response.ok && response.headers.get('Content-Type')?.includes('application/json')) {
            return (await response.json()).apiBase;
        }
    } catch {
        // Vite development and static deployment can use the build-time setting.
    }
    if (location.protocol === 'labflow:') throw new Error('无法读取桌面版 API 地址');
    return import.meta.env.VITE_API_BASE || defaultOrigin;
}

export async function request(path, body) {
    baseUrl ??= location.protocol === 'labflow:' ? '' : await resolveBase();
    const options = { cache: 'no-store', signal: AbortSignal.timeout(35000) };
    if (body !== undefined) {
        options.method = 'POST';
        options.headers = { 'Content-Type': 'application/json', 'X-Control-Token': controlToken };
        options.body = JSON.stringify(body);
    }
    const response = await fetch(baseUrl + path, options);
    const data = await response.json();
    if (!response.ok) {
        const message = data.error || '请求失败';
        const error = new Error(data.request_id ? message + '（请求编号 ' + data.request_id + '）' : message);
        error.requestId = data.request_id;
        error.status = response.status;
        throw error;
    }
    return data;
}

export async function bootstrapStation() {
    const data = await request('/api/v1/bootstrap');
    controlToken = data.control_token;
    return data;
}
