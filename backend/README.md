# 后端

使用 Python 3.11+、PyMySQL 和 MySQL 8.0.23+ 的模拟调度服务，不依赖前端目录。

## 启动

先按[MySQL 配置步骤](MYSQL.md)准备 MySQL 和连接配置，再在本目录运行

```powershell
python run.py
```

也可从项目根目录运行 `python backend/run.py`。默认 API 是 http://127.0.0.1:8765/api/v1/state ，后端不再返回页面。

默认工作站使用项目根目录 `.runtime/console/` 对应的 MySQL 数据，不受启动时工作目录影响。显式 `--data` 相对路径则相对于当前终端目录。

如果用相同的端口、数据目录、工作站配置来源和前端来源重复运行 `backend/run.py`，启动入口会核实已有服务并打印访问地址。需要两个独立实例时，给第二个实例指定不同的 `--data` 和 `--port`。

设备配置及上下线状态均持久化至 MySQL。workcell.json 和模拟流程 JSON 仅在工作站首次初始化时读取。

### 持久化与 HTTP 查询

`persistence/database.py` 管理连接、初始化和事务，`schema.sql` 定义表和索引，`storage.py` 管理控制器锁和事件，`repository.py` 统一处理设备、模板、模拟流程、批次和跨批次查询。控制器和设备使用逻辑路径生成 MySQL 数据范围标识，不创建本地数据库文件。每个运行中的设备账本使用独立连接，预演使用连接级临时表。运行测试请指向独立测试库，测试数据不会随临时目录自动删除。

| 接口（前缀 /api/v1） | 用途 |
| --- | --- |
| GET /history、/events、/alarms/live、/alarms/history | 支持 q、run_id、state、start、end、limit、offset，事件支持 kind。起止时间使用 ISO 8601，含开始、不含结束，无时区按 UTC。limit 为 1 至 500，省略则返回所有匹配项 |
| GET /devices、/devices/{id} | 设备列表支持 q、state，详情含板位、资源和配置版本 |
| POST /devices、/devices/{id}/configuration、/devices/{id}/delete | 新增、修改、删除设备，校验 expected_revision |
| GET /recipes/catalog、/recipes/draft | 模板目录和当前工作站草稿 |
| POST /recipes、/recipes/rename、/recipes/delete、/recipes/draft | 模板保存、改名、软删除和草稿同步 |
| GET /simulations | 用 q 搜索模拟流程名称或编号 |
| POST /simulations、/simulations/update、/simulations/delete | 提交 actor、expected_version。新增版本填 0，更新和删除传 recipe_id 和选中版本。新增、更新附带 recipe |

写请求使用 JSON 和 bootstrap 返回的 X-Control-Token。控制器只监听本机。MySQL 断开后需恢复连接并重启服务。

模拟堆栈出板点和冰箱收板点可共用同一板位 ID 存放多块样品板。堆栈按装载顺序逐块出板，板位和设备资源仍逐动作独占。可在这两类点位设置 `plate_capacity` 为正整数来模拟实际容量，省略或设为 `null` 时不设置固定存板上限。普通工位始终只容纳一块板。

```powershell
python run.py --port 8766 --frontend-origin http://127.0.0.1:5180
```

`--frontend-origin` 可重复指定，提供时替换默认的 127.0.0.1:5173 和 localhost:5173。页面来源、协议和端口须精确匹配；不要添加路径或末尾斜杠。服务仍仅绑定 127.0.0.1。

## 功能目录

```text
backend/
  run.py                        后端启动入口
  lab_orchestrator/
    __init__.py                 对外公共导入
    paths.py                    配置和默认数据目录的统一路径
    api/
      server.py                 HTTP API、输入校验、CORS、启动参数
    application/
      service.py                请求队列、批次管理、模板管理、自动推进
      station.py                工作站、当前批次和调度状态的读取视图
    workflows/
      recipes.py                配方编译、设备匹配、板位校验、模拟预演
      validation.py             工作站校验、依赖拓扑、板位与资源约束
    execution/
      scheduler.py              依赖、设备、资源和板位的放行判断
      engine.py                 资源预约、命令派发、状态核实
      controls.py               暂停、继续、取消、报警和证据恢复
    devices/
      drivers.py                设备协议、注册表、持久化命令路由
      simulator.py              旧模拟入口和兼容账本
      driver/
        driver_base.py          DriverBase、CommonStatus 和统一设备接口
        adapter.py              回调、命令去重、持久化与查询适配
        registry.py             设备类型到具体驱动类的显式映射
        robot/__init__.py       机械臂 transport
        liquid_handler/        移液 transfer
        sealer/                封膜 seal
        peeler/                揭膜 peel
        shaker/                振荡 shake
        fridge/                冷藏 store、retrieve
        stack/                 供板 present
        fluorometer/           荧光 measure
        centrifuge/            离心 centrifuge
        scanner/               扫码 scan
        <设备>/simulation.py   各设备独立的 simulate_* 模拟接口与数据生成
    persistence/
      database.py / schema.sql  MySQL 连接、建表、事务
      repository.py             工作站增删改查
      storage.py                数据库锁、元数据与事件
    demos/
      simulation.py             双板模拟演示、JSON 与时间线报告
    demo.py                     原演示命令的兼容入口
  examples/                     工作站、工作流和配方 JSON
  tests/                        行为测试与启动路径检查
```

业务代码按职责直接导入对应模块。例如：

```python
from lab_orchestrator.application.service import PanelService
from lab_orchestrator.workflows.recipes import compile_recipe, preview_recipe
from lab_orchestrator.devices.drivers import DriverRegistry, DeviceRouter
```

原有 `from lab_orchestrator import Engine, Simulator, validate, run_demo` 继续可用。原来直接导入 `lab_orchestrator.service`、`lab_orchestrator.drivers` 等内部模块的调用方，需要使用上面的新目录路径；`demo.py` 专门保留原命令兼容入口。

## 后续扩展放在哪里

| 扩展内容 | 目录 | 职责边界 |
|---|---|---|
| 新的 HTTP 接口、请求字段和响应格式 | `api/` | 调用应用服务，避免直接修改执行数据库 |
| 批次用例、模板管理和请求协调 | `application/` | 协调工作流、执行器与存储，维持单写入线程 |
| 新的配方规则、流程约束和编译方式 | `workflows/` | 将实验定义转换为可验证的执行步骤 |
| 调度策略 | `execution/scheduler.py` | 判断步骤能否派发，并返回等待原因 |
| 命令状态与故障恢复 | `execution/engine.py`、`execution/controls.py` | 在事务内预约资源、登记命令、核实结果和记录审计 |
| 新的设备协议实现、模拟器和接入路由 | `devices/` | 实现设备边界，不代替执行器推进实验步骤 |
| 数据库结构、迁移和持久化能力 | `persistence/` | 提供事务与数据一致性能力 |
| 演示脚本和模拟报告 | `demos/` | 调用正式模块，便于独立演示和验证 |

HTTP 请求通过 `api → application` 进入业务；应用服务组合 `workflows`、`execution` 和 `devices`。执行器使用 `workflows.validation` 校验流程，通过设备接口派发和查询动作，通过 `persistence` 保存状态。配方预演在函数内调用执行器和模拟器，避免模块加载时循环导入。

调度器根据执行状态判断依赖和资源。实际派发在写事务内读取资源锁和板位后再次判断。状态接口按同一套规则生成 `schedule`，供操作员查看，在读状态时不会预约资源或发送设备命令。

功能目录的 `__init__.py` 通常只声明包；设备驱动例外，各设备的 `__init__.py` 包含其具体驱动类，便于按设备查找和修改。公共快捷导入集中在总包的 `__init__.py`。共享路径通过 `paths.py` 获取，移动业务文件时无需修改各处 `__file__.parents` 层数。运行数据保存在 MySQL 中，默认工作站标识来自项目根目录的 `.runtime/console/`，初始化示例位于 `backend/examples/`。

## 修改设备动作

每类设备一个驱动，每台配置设备一个实例。正式服务和配方预演均按设备 `kind` 选择具体类：

```text
流程步骤 → Engine → DeviceRouter → DriverAdapter → 设备.do_task → 动作函数
完成证据 → DriverAdapter.query → Engine 核实结果并推进
```

例如修改 `lab_orchestrator/devices/driver/fluorometer/__init__.py` 中的 `measure()`，所有调用 `fluorescence.measure` 的流程都会使用该实现：

```python
def measure(self, params):
    settings = params['step']['parameters']
    return {'value': 123.0, 'unit': 'SIM_AU', 'method_id': settings['method_id']}
```

`params` 包含 command_id、device_name、step、now；业务参数放在 `step['parameters']`。基类统一添加板与步骤身份和模拟完成时间，适配层负责去重及落盘。以上代码调整的是模拟行为，接入真实通信还需要真实时间、连接隔离和设备恢复实现。

设备共同继承 `DriverBase`，具有 init_driver、update_status_hook、update_status、do_task、pause_task、stop_task、continue_task、sync_data、reset_alarm 和 close。设备控制接口不支持时返回 False；流程“暂停”仍表示停止新派发、等待在途动作完成。

新增设备：在 `devices/driver/` 新建包，继承 DriverBase，实现动作方法和 `actions` 映射，然后在 `driver/registry.py` 的 DEVICE_TYPES 中显式注册。若新增实验能力，还需在 `workflows/recipes.py` 的操作目录中声明。配置仍使用 `driver: simulated`，`kind` 选择驱动类型。同类多台设备使用不同 id，分别配置资源与板位，各自拥有独立实例与账本。

调整实验步骤顺序、依赖和参数使用流程模板；调整某设备动作的具体实现修改对应驱动函数。已经持久化的命令结果不会因修改函数而重新执行。

## 设备模拟与数据流调试

各设备的模拟数据逻辑放在自己的 `driver/<设备>/simulation.py` 中。例如 `scanner/simulation.py` 的 `simulate_scan()`、`liquid_handler/simulation.py` 的 `simulate_transfer()`、`fluorometer/simulation.py` 的 `simulate_measure()`。设备动作函数默认委托对应的 simulate_* 方法，服务、预演、旧 Simulator 和双板演示共用同一实现。

统一的 Python 调试接口如下：

| 接口 | 用途 |
| --- | --- |
| `device.simulate_task(params)` | 单设备同步模拟调试，返回带 result 的模拟完成证据 |
| `device.simulate_scan(params)` 等 | 设备自己的数据模拟函数；输入为已规范化的 params，修改此函数可改变模拟行为 |
| `device.get_simulation_data(command_id=None)` | 获取某条命令或最近最多 100 条输入/输出快照 |
| `device.clear_simulation_data()` | 只清除内存调试快照，不清除执行账本 |
| `device.sync_data(device_name)` | 状态和最近一条 simulation 快照 |

入口 `params['input_data']` 为 JSON 对象；未提供时读取 `params['step']['input_data']`，两者都没有则使用空对象。各设备生成的 `result['data']` 是可交给下一调试步骤的输出数据。输入、参数、输出与查询快照按 JSON 结构规范化并相互独立，修改返回值不会污染设备缓存；集合、NaN 和无效 Unicode 会被拒绝。

扫码默认使用 expected_barcode，可用 input_data.barcode 模拟其他条码；检测默认值为 100.0，可用 input_data.simulated_value 指定调试值。移液、封膜、揭膜、振荡、存取、供板和离心等模拟接口会在数据对象中增加相应的动作记录。它们是确定性的调试数据，不代表物理或化学模型。

直接运行“扫码 → 移液 → 检测”的数据流示例（在 backend 目录）：

```powershell
python -m lab_orchestrator.demos.device_dataflow --output ../.runtime/dataflow-debug.json
# 可选：从自己的 JSON 文件读取输入数据
python -m lab_orchestrator.demos.device_dataflow --input input.json --output ../.runtime/dataflow-debug.json
```

示例输入：

```json
{"sample_id": "sample_01", "simulated_value": 250.0}
```

输出 JSON 包含原始 input_data、最终 output_data 和逐设备 traces，能够检查条码、移液方法和检测结果在每一步如何传递。示例明确把前一步的 `result['data']` 传给下一设备；生产流程编排目前没有自动绑定上游输出，需要为步骤提供 input_data，后续可在此接口上增加数据依赖绑定。

单设备调试与普通调用走同一条 `do_task → 动作函数 → simulate_*` 路径。simulate_task 不写执行账本、不推进调度时钟，返回的是预定完成证据；真正运行批次继续使用 DeviceRouter/DriverAdapter。批次命令的 result.simulation 会持久化输入/输出快照，重启后可通过 query 或批次命令结果查询；内存快照在重启后重新开始记录。

## 测试和直接调用

先按[MySQL 配置步骤](MYSQL.md)准备 MySQL 和连接配置，再在本目录运行

```powershell
python -m unittest discover -s tests -v
python -m lab_orchestrator.demo
```

外部 Python 调用需将本目录加入模块路径，再 `from lab_orchestrator import Engine, Simulator, run_demo`。当前全部使用模拟驱动。

接口与恢复证据说明见 [操作台与驱动接口](../docs/05-console-and-drivers.md)。

重复启动时会明确提示数据目录或端口冲突。已有后台退出后再启动；无需删除锁文件。启动因端口冲突失败时会释放已取得的数据锁。
