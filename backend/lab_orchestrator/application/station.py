"""Station configuration, active runtime and read-only console views."""

from collections import defaultdict
from itertools import count
import json
from pathlib import Path
import re

from ..core import paths
from ..devices.catalog import catalog
from ..devices.drivers import default_registry
from ..persistence.database import bind_station
from ..persistence.repositories import Repository
from ..persistence.storage import digest
from ..workflows.validation import plate_capacity, validate_workcell


def numbered_devices(devices):
    """
    按设备类型分配显示编号，保留设备标识和原始运行配置。
    Args:
        devices (list): 工作站中的设备配置列表。
    Returns:
        list: 补充编号和显示名称的设备列表。
    """
    ordered = sorted(devices, key=lambda device: device["id"])
    assigned = {}
    used = defaultdict(set)
    for device in ordered:
        if "number" not in device:
            continue
        number = device["number"]
        kind = device["kind"]
        if type(number) is not int or number < 1:
            raise ValueError(f"设备 {device['id']} 的编号必须为正整数")
        if number in used[kind]:
            raise ValueError(f"同类设备编号重复：{kind}-{number}")
        assigned[device["id"]] = number
        used[kind].add(number)

    for device in ordered:
        key = device["id"]
        match = re.search(r"[_-]([1-9][0-9]*)$", key)
        if key not in assigned and match:
            number = int(match.group(1))
            if number not in used[device["kind"]]:
                assigned[key] = number
                used[device["kind"]].add(number)

    for device in ordered:
        key = device["id"]
        kind = device["kind"]
        if key not in assigned:
            number = next(value for value in count(1) if value not in used[kind])
            assigned[key] = number
            used[kind].add(number)

    return [
        {
            **device,
            "number": assigned[device["id"]],
            "display_name": f"{device.get('model_name') or catalog().names.get(device['kind'], device['kind'])}-{assigned[device['id']]}",
        }
        for device in devices
    ]


def station_state(
    cell,
    default_workflow,
    engine,
    session,
    service_error,
    device_states,
    device_controls,
    snapshot=None,
):
    """
    合并批次快照、设备状态和工作站信息供控制台展示。
    Args:
        cell (dict): 工作站的设备、板位、资源和转运配置。
        default_workflow (dict 或 None): 未启动批次时展示的默认工作流，新站点可为空。
        engine (Engine 或 None): 当前批次执行引擎。
        session (dict 或 None): 当前批次的会话记录。
        service_error (str 或 None): 最近一次服务错误信息。
        device_states (dict): 按设备标识索引的运行状态。
        device_controls (dict): 按设备标识索引的上下线控制记录。
        snapshot (dict 或 None): 已由本次控制操作生成的快照，默认为 None。
    Returns:
        dict: 包含板位、会话、设备和服务错误的工作站状态。
    """
    if engine:
        state = snapshot if snapshot is not None else engine.current_snapshot()
        workflow = engine.workflow()
        schedule = engine.inspect_schedule(
            state, service_error=service_error, workflow=workflow
        )
    else:
        state = {
            "state": "empty",
            "run_id": None,
            "version": 0,
            "sim_time": 0,
            "steps": [],
            "commands": [],
            "events": [],
            "locks": [],
            "alarms": [],
            "recoveries": [],
            "positions": {},
            "certainty": {},
            "control_intent": "pause",
        }
        workflow = default_workflow
        schedule = []

    commands = {command["id"]: command for command in state["commands"]}
    locked = {lock["resource"]: commands[lock["command_id"]] for lock in state["locks"]}
    devices = []
    for device in cell["devices"]:
        device_id = device["id"]
        command = locked.get(device_id + ".processing")
        status = device_states[device_id]
        if engine and device_id + ".processing" in engine.scheduler.peer_locks:
            status = "busy"
        if command and status == "idle":
            status = "unknown" if command["state"] == "blocked" else "busy"
        devices.append(
            {
                **device,
                "status": status,
                "enabled": device_controls.get(device_id, {}).get("enabled", True),
                "current_step": command["step_id"] if command else None,
            }
        )

    return {
        **state,
        "devices": devices,
        "locations": cell["locations"],
        "session": session,
        "service_error": service_error,
        "mode": "simulation",
        "workflow": workflow,
        "schedule": schedule,
    }


class Station:
    """控制线程持有工作站和批次组，engine、router、current 指向当前操作对象。"""

    def __init__(self, directory, workcell_path, simulations_path):
        """
        解析工作站和流程来源路径并创建空的并行批次组。
        Args:
            directory (str 或 Path): 工作站数据的逻辑根目录。
            workcell_path (str 或 Path 或 None): 指定的工作站配置文件，缺省时依次查找数据目录和包内配置。
            simulations_path (str 或 Path 或 None): 首次初始化时可选的模拟流程导入目录。
        Returns:
            None: 无返回值。
        """
        self.directory = Path(directory).resolve()
        self.simulations_path = (
            Path(simulations_path).resolve() if simulations_path is not None else None
        )
        self.workcell_path = (
            Path(workcell_path).resolve()
            if workcell_path is not None
            else self.directory / "workcell.json"
        )
        if workcell_path is None and not self.workcell_path.exists():
            self.workcell_path = paths.DEFAULT_WORKCELL
        from .run_group import RunGroup

        self.group = RunGroup()
        self.engine = None
        self.router = None
        self.panel = None
        self.current = None
        self.error = None

    def initialize(self, seed_simulations):
        """
        加载设备目录和驱动，在同一事务中初始化工作站配置及模拟流程。
        Args:
            seed_simulations (Callable): 首次初始化时导入模拟流程的无参回调。
        Returns:
            None: 无返回值。
        """
        self.profiles = catalog().templates
        self.registry = default_registry()
        self.device_controls = {}
        configuration = None
        if self.directory == paths.DEFAULT_DATA_DIR.resolve():
            configuration = self._seed_configuration()
            bind_station(self.directory, configuration["station_id"])
        self.panel = Repository(self.directory / "panel")
        if not self.panel.meta("initialized"):
            with self.panel.transaction():
                if configuration is None:
                    configuration = self._seed_configuration()
                self.apply_configuration(configuration)
                self.panel.save_configuration(configuration)
                seed_simulations()
                self.panel.set_meta("initialized", True)
        self.flow = self.panel.meta("default_workflow")
        self.device_controls = self.panel.meta("device_controls", {})
        self.apply_configuration(self.panel.configuration())
        self.current = self.panel.meta("current")

    def close(self):
        """
        关闭并行批次组并释放工作站仓库连接。
        Args:
            无。
        Returns:
            None: 无返回值。
        """
        try:
            self.group.close()
        finally:
            if self.panel:
                self.panel.close()

    def focus(self, batch):
        """
        将当前记录、引擎和设备路由切换到指定批次。
        Args:
            batch (Batch): 包含批次记录、执行引擎和设备路由的对象。
        Returns:
            None: 无返回值。
        """
        self.current = batch.record
        self.engine = batch.engine
        self.router = batch.router

    def register_listener(self, payload):
        """
        在事务中保存本机 HTTP 监听配置和服务实例标识。
        Args:
            payload (dict): 监听端口、配置来源、允许的前端来源和服务实例标识。
        Returns:
            None: 无返回值。
        """
        with self.panel.transaction():
            self.panel.set_meta("http_listener", payload)

    def state(self, snapshot=None, *, batch=None):
        """
        汇总工作站、设备、当前批次和调度信息，供控制线程只读发布。
        Args:
            snapshot (dict 或 None): 当前操作完成后的引擎快照，默认为 None。
            batch (Batch 或 None): 重复提交时只读返回原批次，保持当前选择，默认为 None。
        Returns:
            dict: 供控制台展示的实时状态。
        """
        engine = batch.engine if batch else self.engine
        if engine:
            self.group.prepare(engine)
        device_states = self.device_states()
        self.last_device_states = device_states
        view = station_state(
            self.workcell_view,
            self.flow,
            engine,
            batch.record if batch else self.current,
            self.error,
            device_states,
            self.active_device_controls,
            snapshot,
        )
        focused = batch or self.group.members.get(view["run_id"])
        if focused and focused.planned_times:
            for entry in view["schedule"]:
                interval = focused.planned_times.get(entry["id"])
                if interval:
                    entry["planned_start_s"], entry["planned_end_s"] = interval
        return {
            **view,
            "workcell_revision": self.workcell_revision,
            "batch_group": self.group.describe(),
            "group_limit": self.group.limit,
        }

    def _seed_configuration(self):
        """
        读取默认站点标识及首次初始化使用的工作站配置。
        Args:
            无。
        Returns:
            dict: 从工作站配置文件读取的设备和站点信息。
        """
        return json.loads(self.workcell_path.read_text(encoding="utf-8-sig"))

    def apply_configuration(self, configuration):
        """
        更新设备编号、配置版本、展示数据和当前生效的设备控制项。
        Args:
            configuration (dict): 要应用的工作站配置。
        Returns:
            None: 无返回值。
        """
        validate_workcell(configuration)
        devices = numbered_devices(configuration["devices"])
        self.configuration = configuration
        self.workcell_revision = digest(configuration)
        self.cell = {
            **configuration,
            "devices": [
                {
                    key: value
                    for key, value in device.items()
                    if key not in ("number", "instance_id")
                }
                for device in configuration["devices"]
            ],
        }
        indexed_devices = {device["id"]: device for device in devices}
        self.workcell_view = {
            **configuration,
            "devices": devices,
            "locations": [
                {
                    **location,
                    "plate_capacity": plate_capacity(location, indexed_devices),
                }
                for location in configuration["locations"]
            ],
        }
        self.active_device_controls = {
            device["id"]: control
            for device in configuration["devices"]
            if (control := self.device_controls.get(device["id"])) is not None
            and control.get("instance_id") == device.get("instance_id")
        }

    def device_states(self):
        """
        结合设备健康信息和手动上下线设置计算可用状态。
        Args:
            无。
        Returns:
            dict: 从设备标识到当前状态的映射。
        """
        health = self.router.health() if self.router else {}
        states = {}
        for device in self.cell["devices"]:
            device_id = device["id"]
            state = device["state"]
            status = health.get(device_id, {})
            if state == "idle":
                if status.get("online") is False or status.get("status") == "offline":
                    state = "offline"
                elif status.get("status") in (
                    "error",
                    "fault",
                    "paused",
                    "uninitialized",
                ):
                    state = "fault"
                # Simulation command uncertainty is tracked by controller recovery locks.
                elif not self.active_device_controls.get(device_id, {}).get(
                    "enabled", True
                ):
                    state = "disabled"
            states[device_id] = state
        for batch in self.group.members.values():
            batch.engine.scheduler.device_states = states
        return states

    def available_cell(self, states=None):
        """
        生成用于流程校验和排程的工作站视图。
        Args:
            states (dict 或 None): 按设备标识索引的可用状态，省略时读取当前设备状态，默认为 None。
        Returns:
            dict: 已将手动停用的设备标记为离线的工作站配置。
        """
        if states is None:
            states = self.device_states()
        return {
            **self.cell,
            "devices": [
                {
                    **device,
                    "state": (
                        "offline"
                        if states[device["id"]] == "disabled"
                        else states[device["id"]]
                    ),
                }
                for device in self.cell["devices"]
            ],
        }
