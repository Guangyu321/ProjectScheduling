# 实验室自动化排程与执行系统

面向机械臂、移液站、封膜机、撕膜机、振荡器、冰箱、耗材堆栈、荧光定量计、离心机和扫码器的可扩展工作站。

目标：正常流程只需人工上料和收料；系统负责多设备分配、板位追踪、过程记录、报警和可核实的故障恢复。

## 当前进度

已实现 **可操作的本地模拟后台、运行控制和可扩展驱动接口**。型号尚未确定，当前全部使用模拟设备。

- 自由流程编排：添加、删除、复制、调整步骤，配置设备、板位和机械臂转运。
- 模板版本保存、JSON 导入导出、隔离预演和预计甘特时间线；批次保存独立流程快照。
- 中文操作台：运行状态、10 类设备、板位、实际执行时间线、报警、日志、批次历史和 JSON 导出。
- 调度状态：查看当前批次哪些步骤可派发，哪些步骤在等依赖、设备、资源或板位。
- 创建正常、回执丢失、结果未知三种模拟批次，自动推进所选模板。
- 暂停、继续和一键结束当前模拟流程。步骤报错后，可重试、继续下一步、跳过或放弃。只有重试和继续下一步需要填写原因。
- 人工证据恢复和故障处理均保留原命令与审计。
- 使用 MySQL 持久化。后端启动时自动结束上次未完成的批次。
- 驱动协议、显式注册表、持久化命令路由和每台设备独立模拟账本。

## 目录结构

```text
backend/                 后端，独立运行
  run.py                 API 启动入口
  lab_orchestrator/      按功能分包的后端代码
    api/                 HTTP API 与服务启动
    application/         批次、模板、应用协调与工作站状态投影
    workflows/           流程编译、预演与校验
    execution/           调度判断、命令执行、运行控制与恢复
    devices/             设备接口、路由与模拟器
    persistence/         数据库、事务与审计事件
    demos/               模拟演示与报告
  examples/              设备与流程配置
  tests/                 后端测试
frontend/                Vue 3 操作台，提供网页版和 Electron 桌面版
  src/                   Vue 界面、工作站状态与 API 客户端
  electron/              桌面窗口和本机 API 转发
  serve.py               可独立托管 Vue 构建产物
  tests/                 前端服务、浏览器和桌面验收
.runtime/console/        默认工作站标识及初始设备配置来源
docs/                    架构与接口文档
```

## 启动前后端

需要 Python 3.11+、Node.js 22.12+ 或 24+、MySQL 8.0.23+。首次使用请按 [Windows MySQL 配置步骤](backend/MYSQL.md) 建立专用库和应用账号，填写项目根目录下的 `.runtime/mysql.json`。连接配置和密码不应提交到 Git。

在项目根目录的 PowerShell 中运行以下命令。第一条命令只需在首次安装依赖或升级时执行。

```powershell
.\venv\Scripts\python.exe -m pip install -r backend/requirements.txt
.\venv\Scripts\python.exe backend/run.py --init-db
```

如需恢复历史数据，请先按配置说明向刚建好表的空库导入 MySQL 备份。随后启动后端。

```powershell
.\venv\Scripts\python.exe backend/run.py
```

MySQL 按 `--data` 的绝对路径隔离工作站，默认路径为项目根目录下的 `.runtime/console`。移动项目时可以通过该参数继续使用原绝对路径。连接失败时后端会报错退出。请备份完整专用库。

另开终端，在项目根目录执行以下命令打开桌面版：

```powershell
Set-Location frontend
npm.cmd ci
npm.cmd run desktop
```

如果使用网页版，在 `frontend` 目录执行 `npm.cmd run dev`，用浏览器打开 [本地操作台](http://127.0.0.1:5173)。桌面和网页连接同一后端。打开、关闭或刷新前端窗口期间，后端继续调度当前批次。使用同一数据目录重启后端时，上次未结束的批次会自动终止。需要新建批次才能再次运行。

后端默认工作站标识取自项目根目录的 `.runtime/console/`，从根目录或 backend 目录启动均沿用原数据。历史页面显示摘要，当前批次可导出完整 JSON。默认每 0.3 秒推进 1 秒虚拟时间，前端每秒刷新。

桌面版用 `LABFLOW_API_BASE` 指定其他本机 API 地址。网页可把 `npm.cmd run build` 生成的 `frontend/dist/` 交给 Python 静态服务。以自定义端口为例：

```powershell
# 终端一
python backend/run.py --port 8766 --frontend-origin http://127.0.0.1:5180
# 终端二
python frontend/serve.py --port 5180 --api-base http://127.0.0.1:8766
```

静态服务在运行时通过 `/config.json` 提供 API 地址。后端需允许浏览器实际使用的前端来源。

详见 [后端说明](backend/README.md)、[前端说明](frontend/README.md) 和 [操作台与驱动接口](docs/05-console-and-drivers.md)。

### 在 VS Code 中调试

打开项目根目录，在「运行和调试」中选择 **LabFlow 前后端联合调试**，按 F5 同时启动两个 Python 服务。打开 [本地操作台](http://127.0.0.1:5173/)。使用调试工具栏的停止按钮，或按 Shift+F5，联合会话会停止两个服务。再次按 F5 会重新启动。后端沿用 MySQL 中默认工作站的模板和批次记录，前端静态服务使用 `frontend/dist/` 中的构建结果。

如果终端提示服务「已在运行」，说明相同端口上还有其他方式启动的实例。先在该实例的启动终端停止它，再启动联合调试，让 VS Code 接管进程。

## 自由组合流程

进入「流程编排」，把左侧节点拖到右侧执行列表的目标位置。列表内可拖动排序，也可选中节点后使用上移、下移、删除和启停按钮。右侧属性面板用于配置设备、板位、时长和控制条件，页面上方可管理模板和样品板位。

仿真预览和新建模拟批次按执行列表运行启用的动作。跨设备或跨板位时，在设备步骤前添加「机械臂转运」。源板位默认取样品板当前位置，目标可选具体板位、「下一设备的板位」或「样品板的最终板位」。「结束」核对最终板位。若旧模板依赖自动搬运，先按校验提示补齐转运节点，再保存或运行。

在「流程编排」上方可加载历史模板版本、重命名、保存副本，以及删除所选版本或整个模板。重命名以最新版本为基础追加版本，删除的版本从模板库隐藏，历史批次保留执行时的流程快照。

`IF / ELIF / ELSE / ENDIF`、`WHILE / ENDWHILE` 和 `DO WHILE / ENDDOWHILE` 支持嵌套。条件根据样品板配置和当前循环轮次，在生成执行计划时计算。`WHILE` 先判断再执行，`DO WHILE` 先执行再判断。循环达到上限时会报告校验错误。禁用设备步骤时跳过该步骤，禁用 `IF` 或循环起始节点时跳过整个控制块。

### 模拟流程和查询

- 首次初始化会读取 [模拟示例目录](backend/examples/simulations/)，可用 `--simulations` 指定其他种子目录。设备按指定的 `--workcell`、数据目录的 `workcell.json` 或默认示例初始化。之后从数据库读取，修改 JSON 文件不会覆盖数据库内容。
- 在「流程编排」的「模拟流程」区域按名称或编号搜索，选择后加载。编辑当前草稿，再选择「草稿另存为模拟流程」或「用草稿更新」。更新和删除时请核对弹窗中的名称和版本。「新建模拟批次」会读取最新目录。已创建批次保留原快照。
- 同一工作站网页端和桌面端共享一份自动保存草稿，后一次保存覆盖前一次。先等待“草稿已保存至数据库”再关闭页面。初次没有数据库草稿时可读取浏览器旧草稿。JSON 导入会生成新草稿，导出会下载本地文件。数据库的 `composer_actions` 表记录模板和草稿操作。
- 「运行日志」和「报警中心」支持关键词、状态或事件类型、本地起止时间和分页。点击批次编号可以进入对应执行日志。未解决的当前报警显示在实时页，已解决或先前批次的报警进入历史页。

## 调度与执行

设备编号按类型分配，例如 `liquid_handler_1` 和 `liquid_handler_2` 显示为「移液站-1」和「移液站-2」。配置可以通过正整数 `number` 显式指定编号，否则沿用设备 ID 末尾的编号并为其余设备分配可用编号。流程设备选择和执行时间线使用同一显示名称，流程文件使用设备 ID 定位设备。只修改 `number` 后，可用原数据目录继续打开已有批次。

扩展设备时，可从 `backend/examples/workcell.json` 复制配置。为新设备填写唯一 `id`，沿用该类型的 `kind`、`driver` 和能力，配置独立的设备资源、板位，并将需要转运的板位登记到 `transport.reachable_locations`。用 `python backend/run.py --workcell <配置路径> --data .runtime/console-multi` 启动拓扑扩展后的工作站。每个 ID 创建同一驱动类的独立对象和命令账本。

参考 [赛默飞 Momentum 的公开功能](https://www.thermofisher.com/order/catalog/product/MOMENTUM)，代码将流程定义、调度判断、命令执行和操作台展示分开。模拟时钟推进时先查询在途命令，再根据最新的依赖、设备和板位状态判断可执行步骤。执行器在事务内重新核对资源并登记命令，再交给设备驱动。

运行一个模拟批次后，选择「调度状态」查看步骤的放行条件和等待原因。设备实际执行区间继续在「运行总览」查看。当前工作站同时执行一个批次，可在同批次内并行执行资源互不冲突的步骤。

## 重复启动提示

每个服务只需在一个终端启动，并保持该终端打开。出现“运行数据正由另一个后台占用”表示已有控制器使用相同数据目录；使用已有服务，或在原终端按 Ctrl+C 停止后再启动。MySQL 连接关闭时会释放控制器锁。

端口被占用时先停止对应服务，或按上面的示例同时修改前端地址和后端允许来源。独立后端实例必须同时使用不同的 `--data` 与 `--port`。

## 验证

从项目根目录执行：

```powershell
Push-Location frontend
npm.cmd ci
npm.cmd run build
Pop-Location
Push-Location backend
python -m unittest discover -s tests -v
Pop-Location
python -m unittest discover -s frontend/tests -p test_frontend.py -v
node --check frontend/electron/main.cjs
```

浏览器和 Electron 验收步骤见 [前端说明](frontend/README.md)。双板示例包含 24 步，直接内核演示用时 49 秒虚拟时间。暂停和恢复可能改变总时长，不能据此推断真实设备性能。

## 直接调用

需要 Python 3.11+，请先安装 backend/requirements.txt 中的依赖并配置 MySQL。以下 Python 示例在 `backend/` 目录运行，或将该目录加入调用方的 Python 模块路径。

```python
from lab_orchestrator import run_demo

report = run_demo('.runtime/my-first-run')  # 必须是尚不存在的新目录
print(report['state'])
print(report['positions'])
```

也可使用便捷入口：

```powershell
cd backend
python -m lab_orchestrator.demo
python -m unittest discover -s tests -v
```

输出目录含 `report.json` 和 `timeline.html`。控制器状态和模拟设备事实保存在 MySQL 中。直接用浏览器打开 HTML 查看时间线。

故障模拟：

```python
from lab_orchestrator import run_demo

# 查询原动作后继续，不会再次移液。
report = run_demo('.runtime/lost-ack-example', {'plate_01.pipette': 'lost_ack'})

# 停留在 blocked，保持资源和板位不确定状态。
report = run_demo('.runtime/unknown-example', {'plate_01.move_to_scan': 'unknown'})
```

使用核心函数控制推进和重启核实：

```python
import json
from pathlib import Path
from lab_orchestrator import Engine, Simulator

cell = json.loads(Path('examples/workcell.json').read_text(encoding='utf-8'))
flow = json.loads(Path('examples/workflow.json').read_text(encoding='utf-8'))
simulator = Simulator('.runtime/manual/devices')
engine = Engine(cell, '.runtime/manual/runtime', simulator)
try:
    engine.submit(flow, key='batch-001')  # 同键同内容返回原批次
    engine.recover()                     # 查询未终结命令，不盲目重发
    result = engine.run_until_complete()
finally:
    engine.close()
    simulator.close()
```

## 文档导航

1. [历史需求与决策来源](docs/01-context.md)
2. [总体架构和模块关系](docs/superpowers/specs/2026-09-24-lab-orchestration-design.md)
3. [设备与业务接口设计](docs/02-contracts.md)
4. [数据、状态机与恢复设计](docs/03-state-and-recovery.md)
5. [当前验收与后续阶段](docs/04-delivery.md)
6. [模拟配置说明](backend/examples/README.md)
7. [操作台与驱动接口](docs/05-console-and-drivers.md)
8. [本轮实施计划](docs/superpowers/plans/2026-09-24-runtime-console.md)

## 当前边界

这是本地模拟系统，尚未接入真实硬件或生产部署。操作人名称为本地审计标签，尚无账号认证与角色权限。十类设备均可登记，操作库可组合其声明的能力。撕膜、离心和耗材出板目前仅为通用模拟动作；真实工艺状态、离心配平和耗材库存需单独实现。

每个工作站同时运行一个批次（可包含多块板），数据库按工作站与批次隔离记录。支持容量 1、能力匹配的可组合步骤、显式转运、跨板依赖和逐板/交错执行。同一块板的条件分支和循环在生成执行计划时展开。基于设备回传结果的运行时分支、耗材库存、工艺时间窗、多批次同时执行、自动缓冲路径规划和优化算法尚未实现。

架构文档描述长期目标；当前实现以本 README 和阶段验收为准。MADSci、EOS、PyLabRobot 仍是候选，未集成，未宣称兼容真实型号。
