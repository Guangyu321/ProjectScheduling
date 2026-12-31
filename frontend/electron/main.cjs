const { app, BrowserWindow, dialog, protocol, session } = require('electron');
const { readFile } = require('node:fs/promises');
const path = require('node:path');

const origin = 'labflow://app';
const assets = path.join(__dirname, '..', 'dist');
const assetTypes = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css' };
const apiPaths = {
    GET: [/^\/api\/v1\/(?:bootstrap|state|history|events|alarms\/(?:live|history)|devices|simulations|recipes|recipes\/(?:catalog|draft)|drivers|requests\/[a-f0-9]{32})$/, /^\/api\/v1\/devices\/[^/]+(?:\/debug)?$/],
    POST: [
        /^\/api\/v1\/runs\/reserve-key$/,
        /^\/api\/v1\/(?:recipes(?:\/(?:reserve-id|draft|preview|validate-action|save-action|rename|delete))?|simulations(?:\/(?:update|delete))?|runs(?:\/[a-z0-9_-]+\/(?:pause|resume|cancel|terminate|recover|select))?|alarms\/[a-z0-9_-]+\/acknowledge|recoveries\/[a-z0-9_-]+\/(?:resolve|handle))$/i,
        /^\/api\/v1\/devices(?:\/[^/]+\/(?:availability|configuration|delete|debug))?$/
    ]
};
const csp = api => "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    + `img-src 'self' data:; connect-src 'self' ${api.replace(/^http:/, 'ws:')}; object-src 'none'; frame-ancestors 'none'; base-uri 'none'`;

protocol.registerSchemesAsPrivileged([
    { scheme: 'labflow', privileges: { standard: true, secure: true, supportFetchAPI: true } }
]);
app.setName('LabFlow');

function configuredApi() {
    const value = new URL(process.env.LABFLOW_API_BASE || 'http://127.0.0.1:8765');
    if (value.protocol !== 'http:' || !['127.0.0.1', 'localhost'].includes(value.hostname) ||
        value.username || value.password || value.pathname !== '/' || value.search || value.hash) {
        throw new Error('LABFLOW_API_BASE 必须是本机 HTTP API 地址，例如 http://127.0.0.1:8765。');
    }
    return value.origin;
}

function jsonError(status, error) {
    return Response.json({ error }, { status });
}

async function forward(request, pathname, api) {
    if (!apiPaths[request.method]?.some(pattern => pattern.test(pathname))) return jsonError(404, '接口不存在。');

    const options = { method: request.method, redirect: 'error', signal: AbortSignal.timeout(34000) };
    if (request.method === 'POST') {
        options.body = await request.text();
        if (Buffer.byteLength(options.body) > 1024 * 1024) return jsonError(413, '请求体超过 1 MiB。');
        options.headers = {
            'Content-Type': 'application/json',
            'X-Control-Token': request.headers.get('X-Control-Token') || ''
        };
    }
    try {
        const upstream = await fetch(api + pathname + new URL(request.url).search, options);
        if (!upstream.headers.get('Content-Type')?.includes('application/json')) {
            return jsonError(502, '工作站 API 返回了无法识别的响应。');
        }
        const requestId = upstream.headers.get('X-Request-ID');
        return new Response(await upstream.text(), {
            status: upstream.status,
            headers: {
                'Content-Type': 'application/json; charset=utf-8',
                'Cache-Control': 'no-store',
                ...(requestId ? { 'X-Request-ID': requestId } : {})
            }
        });
    } catch {
        return jsonError(503, '无法连接本机 Python 后端。');
    }
}

async function handleRequest(request, api) {
    const url = new URL(request.url);
    if (url.host !== 'app' || url.username || url.password || (url.search && (request.method !== 'GET' || !url.pathname.startsWith('/api/')))) return jsonError(404, '页面不存在。');
    const pathname = url.pathname;
    if (pathname.startsWith('/api/')) return forward(request, pathname, api);
    if (request.method !== 'GET') return jsonError(405, '不支持此请求。');
    if (url.pathname === '/config.json') return Response.json({ apiBase: api });

    const relative = pathname === '/' ? 'index.html' : pathname.slice(1);
    if (!['index.html', 'style.css', 'composer.css'].includes(relative) &&
        !/^assets\/[A-Za-z0-9_.-]+\.(?:js|css)$/.test(relative)) return jsonError(404, '页面不存在。');
    try {
        const content = await readFile(path.join(assets, relative));
        return new Response(content, {
            headers: {
                'Content-Type': assetTypes[path.extname(relative)],
                'Content-Security-Policy': csp(api),
                'X-Content-Type-Options': 'nosniff'
            }
        });
    } catch {
        return jsonError(404, '构建文件不存在，请先运行 npm run build。');
    }
}

function openWindow() {
    const window = new BrowserWindow({
        width: 1440, height: 960, minWidth: 760, minHeight: 600,
        backgroundColor: '#f3f6f9', autoHideMenuBar: true,
        webPreferences: { nodeIntegration: false, contextIsolation: true, sandbox: true }
    });
    window.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
    window.webContents.on('will-navigate', event => event.preventDefault());
    window.webContents.on('will-redirect', event => event.preventDefault());
    return window.loadURL(origin + '/');
}

app.whenReady().then(async () => {
    const api = configuredApi();
    await readFile(path.join(assets, 'index.html'));
    session.defaultSession.setPermissionCheckHandler(() => false);
    session.defaultSession.setPermissionRequestHandler((_contents, _permission, respond) => respond(false));
    protocol.handle('labflow', request => handleRequest(request, api));
    await openWindow();
    app.on('activate', () => {
        if (!BrowserWindow.getAllWindows().length) openWindow().catch(fail);
    });
}).catch(fail);

function fail(error) {
    dialog.showErrorBox('LabFlow 启动失败', error.code === 'ENOENT' ? '请先在 frontend 目录运行 npm run build。' : error.message);
    app.exit(1);
}

app.on('window-all-closed', () => {
    if (process.platform !== 'darwin') app.quit();
});
