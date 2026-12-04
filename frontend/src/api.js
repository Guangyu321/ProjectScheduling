const defaultOrigin = 'http://127.0.0.1:8765';
let baseUrl;
let controlToken = '';

async function resolveBase() {
    if (location.protocol === 'labflow:') return '';
    try {
        const response = await fetch('/config.json', { cache: 'no-store' });
        if (response.ok && response.headers.get('Content-Type')?.includes('application/json')) {
            return (await response.json()).apiBase;
        }
    } catch {
        // Vite development and static deployment can use the build-time setting.
    }
    return import.meta.env.VITE_API_BASE || defaultOrigin;
}

export async function request(path, body) {
    baseUrl ??= await resolveBase();
    const options = { cache: 'no-store', signal: AbortSignal.timeout(35000) };
    if (body !== undefined) {
        options.method = 'POST';
        options.headers = { 'Content-Type': 'application/json', 'X-Control-Token': controlToken };
        options.body = JSON.stringify(body);
    }
    const response = await fetch(baseUrl + path, options);
    const data = await response.json();
    if (!response.ok) {
        const error = new Error(data.error || '请求失败');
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
