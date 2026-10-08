# 后端

Python 3.11+ 标准库实现的模拟调度服务，不依赖前端目录。

## 启动

在本目录运行：

```powershell
python run.py
```

也可从项目根目录运行 `python backend/run.py`。默认 API 是 http://127.0.0.1:8765/api/v1/state ，后端不再返回页面。

默认数据库仍为项目根目录 `.runtime/console/`，与拆分前一致，不受启动时工作目录影响。显式 `--data` 相对路径则相对于当前终端目录。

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
    workflows/
      recipes.py                配方编译、设备匹配、转运生成、模拟预演
      validation.py             工作站校验、依赖拓扑、板位与资源约束
    execution/
      engine.py                 资源预约、命令派发、状态核实、调度
      controls.py               暂停、继续、取消、报警和证据恢复
    devices/
      drivers.py                设备协议、注册表、持久化命令路由
      simulator.py              模拟设备和独立设备账本
    persistence/
      storage.py                SQLite、事务、数据库锁、迁移、事件记录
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
| 调度策略、运行状态机和故障恢复 | `execution/` | 控制命令与资源状态，保持恢复审计 |
| 新的设备协议实现、模拟器和接入路由 | `devices/` | 实现设备边界，不代替执行器推进实验步骤 |
| 数据库结构、迁移和持久化能力 | `persistence/` | 提供事务与数据一致性能力 |
| 演示脚本和模拟报告 | `demos/` | 调用正式模块，便于独立演示和验证 |

HTTP 请求通过 `api → application` 进入业务；应用服务组合 `workflows`、`execution` 和 `devices`。执行器使用 `workflows.validation` 校验流程，通过设备接口派发和查询动作，通过 `persistence` 保存状态。配方预演在函数内调用执行器和模拟器，避免模块加载时循环导入。

功能目录的 `__init__.py` 只声明包；公共快捷导入集中在总包的 `__init__.py`。共享路径通过 `paths.py` 获取，移动业务文件时无需修改各处 `__file__.parents` 层数。默认运行数据仍是项目根目录 `.runtime/console/`，原配置仍位于 `backend/examples/`。

## 测试和直接调用

在本目录运行：

```powershell
python -m unittest discover -s tests -v
python -m lab_orchestrator.demo
```

外部 Python 调用需将本目录加入模块路径，再 `from lab_orchestrator import Engine, Simulator, run_demo`。当前全部使用模拟驱动。

接口与恢复证据说明见 [操作台与驱动接口](../docs/05-console-and-drivers.md)。

重复启动时会明确提示数据目录或端口冲突。已有后台退出后再启动；无需删除锁文件。启动因端口冲突失败时会释放已取得的数据锁。
