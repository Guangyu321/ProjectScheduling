# Vue 与 Electron 操作台

Vue 3 单文件组件通过 Vite 构建。网页版和 Electron 桌面版共用 `src/` 和 `dist/`。Python 服务独立执行排程并保存批次与模板。

## 启动后端

需要 Python 3.11+。在项目根目录开启一个终端：

```powershell
python backend/run.py
```

默认 API 为 `http://127.0.0.1:8765`。关闭桌面窗口、网页或前端服务后，运行中的批次由 Python 后端继续调度。

## 启动 Electron 桌面版

另开终端，进入项目的 `frontend` 目录。需要 Node.js 22.12+ 或 24+：

```powershell
npm.cmd ci
npm.cmd run desktop
```

首次启动会获取 Electron 运行时。此命令构建 Vue 界面并打开桌面窗口。后端稍后启动时，操作台会自动尝试连接。桌面端可在启动前用环境变量指定其他本机后端，例如 `$env:LABFLOW_API_BASE = 'http://127.0.0.1:8766'`。

可先用 `node --version` 检查当前终端使用的版本。Node.js 20 无法运行本项目的 Vite。若已经有前端服务监听 5173，直接打开已有页面即可。后端提示运行数据被占用时，先确认 8765 上的服务是否已经启动。

桌面主进程在 `electron/main.cjs`，通过 `labflow://app` 加载构建产物，并将调度 API 请求转发至配置的本机后端。网页和桌面端共享同一工作站的 MySQL 草稿、模板、模拟流程、设备及运行记录。可用 JSON 导入导出带走草稿。

## 启动网页版

在 `frontend` 目录执行：

```powershell
npm.cmd ci
npm.cmd run dev
```

浏览器打开 [本地操作台](http://127.0.0.1:5173)。开发服务支持热更新。用 `$env:VITE_API_BASE = 'http://127.0.0.1:8766'` 可覆盖开发或静态构建的默认 API。

生产构建使用 `npm.cmd run build`。可部署 `dist/`，或用原本的 Python 静态服务启动：

```powershell
python serve.py
# 自定义前端和后端端口
python serve.py --port 5180 --api-base http://127.0.0.1:8766
```

静态服务通过 `/config.json` 提供 `--api-base`。修改浏览器前端来源时，后端需允许对应来源，例如 `python backend/run.py --port 8766 --frontend-origin http://127.0.0.1:5180`。API 配置填写包含协议和端口的地址。

重复运行 `serve.py` 时，如果当前端口提供相同的构建页面和 API 地址，启动入口会打印已有页面的地址。端口上运行其他程序或 API 地址不同时，启动入口会报告冲突。

## 代码目录

- `src/App.vue` 提供导航、运行控制与工作站状态。
- `src/components/` 包含流程编排、预演时间线、运行与调度视图、报警恢复和表单。
- `src/useStation.js` 管理状态轮询、重连和控制操作。HTTP 请求集中在 `src/api.js`。
- `public/` 保存现有界面样式。Vite 构建时将它们复制到 `dist/`。
- `electron/main.cjs` 负责桌面窗口和本机 API 转发。

## 验证

在 `frontend` 目录运行：

```powershell
npm.cmd run build
python -m unittest discover -s tests -p test_frontend.py -v
$env:RUN_LEGACY_SMOKE = '1'
node tests/browser-flexible.cjs
node tests/electron-smoke.cjs
```

浏览器验收使用 Playwright 和 Chrome，Electron 验收使用 Playwright 和项目安装的 Electron。可通过 `NODE_PATH` 指定 Playwright 所在的 `node_modules`，通过 `PYTHON` 指定 Python 可执行文件。两个验收脚本用独立数据目录创建模拟批次，截图位于项目根目录的 `.runtime/`。
