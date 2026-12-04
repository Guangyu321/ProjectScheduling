# 实验室自动化排程与执行系统

面向机械臂、移液站、封膜机、撕膜机、振荡器、冰箱、耗材堆栈、荧光定量计、离心机和扫码器的可扩展工作站。

目标：正常流程只需人工上料和收料；系统负责多设备分配、板位追踪、过程记录、报警和可核实的故障恢复。

## 当前进度

已实现 **可操作的本地模拟后台、运行控制和可扩展驱动接口**。型号尚未确定，当前全部使用模拟设备。

- 自由流程编排：添加、删除、复制、调整步骤，配置设备和板位，自动补齐机械臂转运。
- 模板版本保存、JSON 导入导出、隔离预演和预计甘特时间线；批次保存独立流程快照。
- 中文操作台：运行状态、10 类设备、板位、实际执行时间线、报警、日志、批次历史和 JSON 导出。
- 调度状态：查看当前批次哪些步骤可派发，哪些步骤在等依赖、设备、资源或板位。
- 创建正常、回执丢失、结果未知三种模拟批次，自动推进所选模板。
- 暂停、继续、取消；未知动作保留资源锁，报警确认不会解除阻塞。
- 人工证据恢复：确认完成，或确认未执行后用新命令重试；保留原命令与审计。
- SQLite 持久化、旧数据库兼容迁移、服务重启后核实并暂停。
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
.runtime/console/        已有运行数据，拆分后继续沿用
docs/                    架构与接口文档
```

## 启动前后端

需要 Python 3.11+、Node.js 22.12+ 或 24+。在项目根目录打开一个终端启动后端：

```powershell
python backend/run.py
```

另开终端，在项目根目录执行以下命令打开桌面版：

```powershell
Set-Location frontend
npm.cmd ci
npm.cmd run desktop
```

如果使用网页版，在 `frontend` 目录执行 `npm.cmd run dev`，用浏览器打开 [本地操作台](http://127.0.0.1:5173)。桌面和网页连接同一后端。关闭窗口后，运行中的批次由后端继续调度。停止后端后，使用同一数据目录重启会核实并暂停当前批次。

后端默认数据目录固定为项目根目录的 `.runtime/console/`，从根目录或 backend 目录启动均沿用原数据。历史页面显示摘要，当前批次可导出完整 JSON。默认每 0.3 秒推进 1 秒虚拟时间，前端每秒刷新。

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

打开项目根目录，在「运行和调试」中选择 **LabFlow 前后端联合调试**，按 F5 同时启动两个 Python 服务。打开 [本地操作台](http://127.0.0.1:5173/)。使用调试工具栏的停止按钮，或按 Shift+F5，联合会话会停止两个服务。再次按 F5 会重新启动。后端沿用 `.runtime/console/` 中的模板和批次记录，前端静态服务使用 `frontend/dist/` 中的构建结果。

如果终端提示服务「已在运行」，说明相同端口上还有其他方式启动的实例。先在该实例的启动终端停止它，再启动联合调试，让 VS Code 接管进程。

## 自由组合流程

进入「流程编排」，把左侧节点拖到右侧执行列表的目标位置。列表内可拖动排序，也可选中节点后使用上移、下移、删除和启停按钮。右侧属性面板用于配置设备、板位、时长和控制条件，模板与样品板位可在「流程设置」中管理。

「设备操作」中的「机械臂转运」可指定目标板位、预计时长和超时。源板位默认取样品板当前所在位置，也可以指定板位进行校验。后续步骤如果使用当前板位，系统会直接执行该步骤。

内置「机械臂转运双板示例」展示显式搬运和逐板执行。「流程设置」可加载历史模板版本、重命名、保存副本，以及删除所选版本或整个模板。重命名以最新版本为基础追加版本，删除的版本从模板库隐藏，历史批次保留执行时的流程快照。

`IF / ELIF / ELSE / ENDIF`、`WHILE / ENDWHILE` 和 `DO WHILE / ENDDOWHILE` 支持嵌套。条件根据样品板配置和当前循环轮次，在生成执行计划时计算。`WHILE` 先判断再执行，`DO WHILE` 先执行再判断。循环达到上限时会报告校验错误。禁用设备步骤时跳过该步骤，禁用 `IF` 或循环起始节点时跳过整个控制块。

更新后需要重启前后端并刷新页面。模板修改只用于新批次，当前批次继续使用其创建时的快照。

## 调度与执行

设备编号按类型分配，例如 `liquid_handler_1` 和 `liquid_handler_2` 显示为「移液站-1」和「移液站-2」。配置可以通过正整数 `number` 显式指定编号，否则沿用设备 ID 末尾的编号并为其余设备分配可用编号。流程设备选择和执行时间线使用同一显示名称，流程文件使用设备 ID 定位设备。只修改 `number` 后，可用原数据目录继续打开已有批次。

扩展设备时，可从 `backend/examples/workcell.json` 复制配置。为新设备填写唯一 `id`，沿用该类型的 `kind`、`driver` 和能力，配置独立的设备资源、板位，并将需要转运的板位登记到 `transport.reachable_locations`。用 `python backend/run.py --workcell <配置路径> --data .runtime/console-multi` 启动拓扑扩展后的工作站。每个 ID 创建同一驱动类的独立对象和命令账本。

参考 [赛默飞 Momentum 的公开功能](https://www.thermofisher.com/order/catalog/product/MOMENTUM)，代码将流程定义、调度判断、命令执行和操作台展示分开。模拟时钟推进时先查询在途命令，再根据最新的依赖、设备和板位状态判断可执行步骤。执行器在事务内重新核对资源并登记命令，再交给设备驱动。

运行一个模拟批次后，选择「调度状态」查看步骤的放行条件和等待原因。设备实际执行区间继续在「运行总览」查看。当前工作站同时执行一个批次，可在同批次内并行执行资源互不冲突的步骤。

## 重复启动提示

每个服务只需在一个终端启动，并保持该终端打开。出现“运行数据正由另一个后台占用”表示已有控制器使用相同数据目录；使用已有服务，或在原终端按 Ctrl+C 停止后再启动。无需删除数据库或 .lock 文件，锁随进程退出自动释放。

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

需要 Python 3.11+，无需安装第三方库。以下 Python 示例在 `backend/` 目录运行，或将该目录加入调用方的 Python 模块路径。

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

输出目录含 `runtime.sqlite`（控制器状态）、`devices.sqlite`（模拟设备事实）、`report.json` 和 `timeline.html`。直接用浏览器打开 HTML 查看时间线。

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
simulator = Simulator('.runtime/manual/devices.sqlite')
engine = Engine(cell, '.runtime/manual/runtime.sqlite', simulator)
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

当前每个执行数据库只容纳一个批次（可包含多块板），操作台将历次批次保存在独立目录。支持容量 1、能力匹配的可组合步骤、自动转运、跨板依赖和逐板/交错执行。同一块板的条件分支和循环在生成执行计划时展开。基于设备回传结果的运行时分支、耗材库存、工艺时间窗、多批次同时执行、自动缓冲路径规划和优化算法尚未实现。

架构文档描述长期目标；当前实现以本 README 和阶段验收为准。MADSci、EOS、PyLabRobot 仍是候选，未集成，未宣称兼容真实型号。
