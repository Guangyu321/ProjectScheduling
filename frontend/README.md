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
- `src/views/` 包含运行与调度、设备管理、单机调试、流程编排、报警恢复和记录查询页面。
- `src/components/` 包含时间线、弹窗、步骤列表和可复用表单。
- `src/utils/` 提供显示标签、流程节点定义和模板处理函数。
- `src/composables/useStation.js` 首次通过 HTTP 加载工作站，再用 WebSocket 接收状态和增量事件。HTTP 控制操作后重新同步游标。连接失败或连续 30 秒没有收到消息时恢复每秒一次的 HTTP 查询，重连间隔从 1 秒逐步增加至最多 30 秒。悬停连接状态可查看当前同步方式。
- `src/views/WorkflowComposer.vue` 组装流程编辑器。每个实例独立使用 `useDraft` 管理草稿同步，`useWorkflow` 编辑节点，`useRecipe` 管理模板和运行快照，`usePreview` 处理校验、预览及文件导入导出，`useSimulation` 管理模拟流程。
- `src/api/client.js` 负责请求、控制令牌和错误信息。`devices.js`、`recipes.js` 和 `batches.js` 分别维护设备、流程和批次接口。
- `public/` 保存现有界面样式。Vite 构建时将它们复制到 `dist/`。
- `electron/main.cjs` 负责桌面窗口和本机 API 转发。

## 验证

在 `frontend` 目录运行：

```powershell
npm.cmd run build
node --test tests/*.test.mjs
python -m unittest discover -s tests -p test_frontend.py -v
$env:RUN_LEGACY_SMOKE = '1'
node tests/browser-flexible.cjs
node tests/electron-smoke.cjs
```

浏览器验收使用 Playwright 和 Chrome，Electron 验收使用 Playwright 和项目安装的 Electron。可通过 `NODE_PATH` 指定 Playwright 所在的 `node_modules`，通过 `PYTHON` 指定 Python 可执行文件。两个验收脚本用独立数据目录创建模拟批次，截图位于项目根目录的 `.runtime/`。

## 验证并行操作

工作站有运行中的批次时，在「运行总览」点击「加入并行批次」。创建后可用上方下拉框切换当前批次。切换会同步到本工作站的其他客户端，提交旧批次的控制表单前请再次核对批次编号。报警中心也提供批次切换。

在已配置好 Playwright 和独立测试数据库的前端终端运行以下命令。此项测试会启动独立的本地前后端并提交两个模拟批次。

```powershell
$env:RUN_PARALLEL_SMOKE = '1'
try { node tests/browser-flexible.cjs } finally { Remove-Item Env:RUN_PARALLEL_SMOKE }
```
