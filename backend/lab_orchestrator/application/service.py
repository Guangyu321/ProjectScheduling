"""A single owning thread serializes all HTTP/user and scheduler operations."""

from concurrent.futures import Future
from datetime import datetime, timezone
import copy
import json
from pathlib import Path
from queue import Queue, Empty
import threading
import time
from uuid import uuid4
from ..execution.controls import ConflictError, TERMINAL_RUN_STATES
from ..devices.drivers import DeviceRouter, default_registry
from ..execution.engine import Engine
from ..persistence.storage import Store, digest
from ..persistence.repository import Repository, utc
from ..workflows.validation import (
    plate_capacity,
    require_available_route,
    validate,
    validate_workcell,
)
from ..workflows.recipes import (
    compile_recipe,
    operation_catalog,
    preview_recipe,
    validate_custom_action,
)
from ..paths import EXAMPLES_DIR
from .station import numbered_devices, station_state
from .device_debug import debug_options, run_device_demo
from .device_configuration import (
    DeviceNotFoundError,
    change_device,
    device_resources,
    device_slots,
    profile_options,
)

SCENARIOS = {
    "normal": {},
    "lost_ack": {"plate_01.pipette": "lost_ack"},
    "unknown": {"plate_01.move_to_scan": "unknown"},
}


class BatchNotFoundError(ValueError):
    """A queued control targets a batch other than the active one."""


class PanelService:
    def __init__(
        self, directory, auto_interval=0.3, *, workcell_path=None, simulations_path=None
    ):
        """
        初始化控制台服务，启动工作线程并等待工作站就绪。
        Args:
            directory (str 或 Path): 区分工作站和批次数据的逻辑目录。
            auto_interval (float 或 None): 自动推进间隔，范围为 0.05 至 60 秒，传入 None 时关闭自动推进，默认为 0.3。
            workcell_path (str 或 Path 或 None): 初始工作站配置路径，缺省时使用内置配置，默认为 None。
            simulations_path (str 或 Path 或 None): 模拟流程来源目录，缺省时使用示例目录，默认为 None。
        Returns:
            None: 无返回值。
        """
        if auto_interval is not None and (
            type(auto_interval) not in (int, float) or not 0.05 <= auto_interval <= 60
        ):
            raise ValueError("auto_interval must be between 0.05 and 60 seconds")
        self.directory = Path(directory).resolve()
        self.simulations_path = (
            Path(simulations_path).resolve()
            if simulations_path is not None
            else EXAMPLES_DIR / "simulations"
        )
        self.workcell_path = (
            Path(workcell_path).resolve()
            if workcell_path is not None
            else self.directory / "workcell.json"
        )
        self.workcell_source = (
            Path(workcell_path).resolve()
            if workcell_path is not None
            else EXAMPLES_DIR / "workcell.json"
        )
        self.auto_interval = auto_interval
        self.queue = Queue()
        self.ready = Future()
        self._closed = False
        self._error = None
        self.thread = threading.Thread(
            target=self._worker, name="lab-controller", daemon=True
        )
        self.thread.start()
        try:
            self.ready.result()
        except BaseException:
            self._closed = True
            raise

    def call(self, action, **payload):
        """
        将操作提交到工作线程，最多等待 30 秒获取结果。
        Args:
            action (str): 服务操作名称。
            **payload (dict): 传给该操作的关键字参数。
        Returns:
            dict、list 或 None: 操作结果、查询记录或空结果。
        """
        if self._closed:
            raise RuntimeError("Control service is closed")
        future = Future()
        self.queue.put((action, payload, future))
        # Accepted operations finish exactly once; HTTP disconnects do not cancel them.
        return future.result(timeout=30)

    def _worker(self):
        """
        加载工作站和批次，串行处理请求并按设定间隔推进模拟。
        Args:
            无。
        Returns:
            None: 无返回值。
        """
        self.engine = None
        self.router = None
        self.panel = None
        self.current = None
        try:
            self.example_cell = json.loads(
                (EXAMPLES_DIR / "workcell.json").read_text(encoding="utf-8")
            )
            self.registry = default_registry()
            self.device_controls = {}
            self.panel = Repository(self.directory / "panel")
            if not self.panel.meta("initialized"):
                with self.panel.transaction():
                    self.panel.set_meta(
                        "default_workflow",
                        json.loads(
                            (EXAMPLES_DIR / "workflow.json").read_text(encoding="utf-8")
                        ),
                    )
                    configuration = self._seed_configuration()
                    self._apply_configuration(configuration)
                    self.panel.save_configuration(configuration)
                    examples, errors = self._seed_simulations()
                    for record in examples:
                        self.panel.put_recipe(record, simulation=True)
                    self.panel.set_meta("seed_errors", errors)
                    self.panel.set_meta("initialized", True)
            self.flow = self.panel.meta("default_workflow")
            self.device_controls = self.panel.meta("device_controls", {})
            self._apply_configuration(self.panel.configuration())
            self.current = self.panel.meta("current")
            if self.current:
                self._open(self.current)
                if self.engine.run_state() not in TERMINAL_RUN_STATES:
                    self.engine.terminate(actor="system:service-restart")
                self._save_summary()
            self.ready.set_result(True)
            deadline = time.monotonic() + (self.auto_interval or 3600)
            while True:
                timeout = (
                    max(0, deadline - time.monotonic()) if self.auto_interval else None
                )
                try:
                    item = self.queue.get(timeout=timeout)
                except Empty:
                    item = None
                if item:
                    action, payload, future = item
                    if action == "close":
                        future.set_result(None)
                        break
                    try:
                        future.set_result(self._dispatch(action, payload))
                    except Exception as exc:
                        future.set_exception(exc)
                if self.auto_interval and time.monotonic() >= deadline:
                    if self.engine and not self._error:
                        try:
                            state = self.engine.run_state()
                            # Known in-flight commands still need monitoring while
                            # other commands are waiting for end-of-run evidence.
                            if state in ("running", "pausing", "cancelling") or (
                                state == "blocked"
                                and self.engine.store.meta("control_intent") == "cancel"
                                and self.engine.store.db.execute(
                                    "SELECT 1 FROM steps WHERE scope_id=@scope_id AND state IN ('dispatching','running','reconciling')"
                                ).fetchone()
                            ):
                                self._tick()
                                self._save_summary()
                        except Exception as exc:
                            self._error = f"{type(exc).__name__}: {exc}"
                    deadline = time.monotonic() + self.auto_interval
        except BaseException as exc:
            if not self.ready.done():
                self.ready.set_exception(exc)
            self._error = f"{type(exc).__name__}: {exc}"
        finally:
            if self.engine:
                self.engine.close()
            if self.router:
                self.router.close()
            if self.panel:
                self.panel.close()

    def _open(self, record):
        """
        按批次记录恢复设备路由和执行引擎。
        Args:
            record (dict): 包含会话标识和运行配置的批次记录。
        Returns:
            None: 无返回值。
        """
        path = self.directory / "batches" / record["session_id"]
        with_config = Store(path / "runtime")
        try:
            batch_cell = with_config.meta("workcell", self.cell)
        finally:
            with_config.close()
        router = DeviceRouter(
            batch_cell,
            path / "devices",
            self.registry,
            faults=record.get("faults", SCENARIOS[record["scenario"]]),
        )
        try:
            engine = Engine(batch_cell, path / "runtime", router)
        except BaseException:
            router.close()
            raise
        self.router = router
        self.engine = engine

    def _save_summary(self):
        """
        将当前引擎快照中的批次进度和状态写入历史摘要。
        Args:
            无。
        Returns:
            None: 无返回值。
        """
        if not self.engine:
            return
        state = self.engine.snapshot()
        summary = {
            **self.current,
            "state": state["state"],
            "sim_time": state["sim_time"],
            "completed": sum(s["state"] == "succeeded" for s in state["steps"]),
            "total": len(state["steps"]),
        }
        with self.panel.transaction():
            self.panel.update_summary(summary)

    def _state(self):
        """
        汇总工作站、设备、当前批次和调度信息。
        Args:
            无。
        Returns:
            dict: 供控制台展示的实时状态。
        """
        device_states = self._device_states()
        return {
            **station_state(
                self.workcell_view,
                self.flow,
                self.engine,
                self.current,
                self._error,
                device_states,
                self.active_device_controls,
            ),
            "workcell_revision": self.workcell_revision,
        }

    def _seed_configuration(self):
        """
        读取工作站首次初始化使用的 JSON 文件。
        Args:
            无。
        Returns:
            dict: 从指定路径或内置示例加载的工作站配置。
        """
        path = (
            self.workcell_path if self.workcell_path.exists() else self.workcell_source
        )
        return json.loads(path.read_text(encoding="utf-8-sig"))

    def _apply_configuration(self, configuration):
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

    def _seed_simulations(self):
        # Template visibility depends on the topology, while preview checks live availability.
        """
        读取模拟流程示例，检查重复版本并收集加载错误。
        Args:
            无。
        Returns:
            tuple: 依次为成功加载的记录列表和错误消息列表。
        """
        topology = {
            **self.cell,
            "devices": [{**device, "state": "idle"} for device in self.cell["devices"]],
        }
        records = []
        errors = []
        sources = {}
        try:
            files = sorted(
                path
                for path in self.simulations_path.iterdir()
                if path.suffix.lower() == ".json"
            )
        except OSError as exc:
            return [], [
                f"无法读取模拟示例目录 {self.simulations_path.name}：{exc.strerror}"
            ]
        for path in files:
            try:
                recipe = json.loads(path.read_text(encoding="utf-8-sig"))
                if (
                    not isinstance(recipe, dict)
                    or not isinstance(recipe.get("id"), str)
                    or not recipe["id"]
                ):
                    raise ValueError("请填写流程标识 id")
                # Exported user templates must not alias their editable database versions.
                if not recipe["id"].startswith("builtin_"):
                    recipe["id"] = "builtin_" + recipe["id"]
                for op in recipe.get("operations") or []:
                    if (
                        isinstance(op, dict)
                        and op.get("capability") == "plate.transport"
                        and not op.get("device_id")
                    ):
                        op["device_id"] = topology["transport"]["robot_id"]
                compile_recipe(topology, recipe)
                key = (recipe["id"], recipe["version"])
                if key in sources:
                    raise ValueError(f"流程标识和版本与 {sources[key]} 重复")
                sources[key] = path.name
                records.append({"recipe": recipe, "builtin": True, "file": path.name})
            except json.JSONDecodeError as exc:
                errors.append(
                    f"{path.name}：JSON 格式错误，第 {exc.lineno} 行，第 {exc.colno} 列"
                )
            except (OSError, ValueError, TypeError, RecursionError) as exc:
                errors.append(f"{path.name}：{exc}")
        return records, errors

    def _starter_recipe(self):
        """
        选取首个模拟流程作为初稿，没有示例时构造串行流程。
        Args:
            无。
        Returns:
            dict: 用于初始化编辑器的流程定义。
        """
        examples = self.panel.recipes(simulation=True)
        if examples:
            return examples[0]["recipe"]
        locations = {slot["id"] for slot in self.cell["locations"]}
        return {
            "id": "recipe_" + uuid4().hex[:12],
            "name": "新流程",
            "version": 1,
            "execution_mode": "serial",
            "plates": [
                plate
                for plate in self.flow["plates"]
                if {plate["initial_location"], plate["final_location"]} <= locations
            ],
            "operations": [],
        }

    def _device(self, device_id):
        """
        查询单台设备的配置和可编辑范围。
        Args:
            device_id (str): 目标设备的唯一标识。
        Returns:
            dict: 设备、板位、资源、固定标志及配置版本。
        """
        device = next(
            (row for row in self._state()["devices"] if row["id"] == device_id), None
        )
        if device is None:
            raise DeviceNotFoundError("未找到设备")
        fixed = device_id == self.cell["transport"]["robot_id"]
        return {
            "device": device,
            "slots": device_slots(self.configuration, device_id),
            "resources": device_resources(self.configuration, device_id),
            "fixed": fixed,
            "workcell_revision": self.workcell_revision,
        }

    def _debug_device(self, device_id, submission=None):
        """
        查询单机调试选项，或核对配置版本后执行一次模拟。
        Args:
            device_id (str): 目标设备的唯一标识。
            submission (dict 或 None): 含配置版本、动作及输入的请求，为空时仅查询选项，默认为 None。
        Returns:
            dict: 可用动作和配置版本，或本次模拟的输入输出记录。
        """
        device = next(
            (row for row in self.cell["devices"] if row["id"] == device_id), None
        )
        if device is None:
            raise DeviceNotFoundError("未找到设备")
        transport = self.cell["transport"]
        if submission is None:
            return {
                "workcell_revision": self.workcell_revision,
                "demos": debug_options(device, transport),
            }
        if submission["expected_revision"] != self.workcell_revision:
            raise ConflictError("设备配置已更新，请重新加载调试动作。")
        return run_device_demo(
            device,
            transport,
            submission["capability"],
            submission["parameter_value"],
            submission["input_data"],
        )

    def _change_device(
        self, action, actor, expected_revision, device_id=None, device=None
    ):
        """
        核对配置版本和批次状态，保存设备变更并刷新工作站。
        Args:
            action (str): 设备操作，可选 create、update 或 delete。
            actor (str): 执行本次操作的人员姓名。
            expected_revision (str): 提交时所依据的工作站配置摘要。
            device_id (str 或 None): 待更新或删除的设备标识，默认为 None。
            device (dict 或 None): 新建或修改的配置，删除时可省略，默认为 None。
        Returns:
            dict: 更新后的工作站状态。
        """
        if not isinstance(actor, str) or not actor.strip() or len(actor) > 100:
            raise ValueError("请填写操作人")
        if (
            expected_revision != self.workcell_revision
            or digest(self.panel.configuration()) != self.workcell_revision
        ):
            raise ConflictError("工作站配置已更新，请刷新后重试。")
        current = self.engine.snapshot() if self.engine else None
        if current and (
            current["state"] not in TERMINAL_RUN_STATES or current["locks"]
        ):
            raise ConflictError("请先结束当前批次并确认资源释放，再修改设备配置")
        updated = change_device(
            self.configuration, self.example_cell, action, device_id, device
        )
        validate_workcell(updated)
        numbered_devices(updated["devices"])
        self._guard_device_references(
            updated, device_id if action == "delete" else None, current
        )
        with self.panel.transaction():
            self.panel.save_configuration(updated)
        self._apply_configuration(updated)
        return self._state()

    def _guard_device_references(self, updated, deleted_id, current):
        """
        检查设备或板位变更是否影响在位样品板和已有引用。
        Args:
            updated (dict): 拟保存的工作站配置。
            deleted_id (str 或 None): 被删除的设备标识，未删除设备时为空。
            current (dict 或 None): 当前批次快照，没有批次时为空。
        Returns:
            None: 无返回值。
        """
        removed = {slot["id"] for slot in self.configuration["locations"]} - {
            slot["id"] for slot in updated["locations"]
        }
        if current and removed.intersection(current["positions"].values()):
            raise ConflictError("板位仍有样品板，请先完成转移")
        removed.update(
            set(self.configuration["transport"]["reachable_locations"])
            - set(updated["transport"]["reachable_locations"])
        )
        if not removed and deleted_id is None:
            return
        for record in self.panel.recipes() + self.panel.recipes(simulation=True):
            if record.get("deleted_at"):
                continue
            recipe = record["recipe"]
            bindings = [op.get("device_id") for op in recipe["operations"]]
            slots = {
                plate[field]
                for plate in recipe["plates"]
                for field in ("initial_location", "final_location")
            }
            slots.update(
                op.get(field)
                for op in recipe["operations"]
                for field in ("location", "source", "target")
            )
            if (
                deleted_id is not None and deleted_id in bindings
            ) or removed.intersection(slots):
                raise ConflictError(
                    f"模板「{recipe['name']}」v{recipe['version']} 引用了此设备或板位，请先更新模板引用"
                )

    def _device_states(self):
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
        if self.engine:
            self.engine.scheduler.device_states = states
        return states

    def _available_cell(self):
        """
        生成用于流程校验和排程的工作站视图。
        Args:
            无。
        Returns:
            dict: 已将手动停用的设备标记为离线的工作站配置。
        """
        states = self._device_states()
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

    def _set_device_enabled(self, device_id, enabled, actor):
        """
        检查设备健康状态和资源占用，保存上下线设置。
        Args:
            device_id (str): 目标设备的唯一标识。
            enabled (bool): True 表示上线，False 表示停用。
            actor (str): 执行本次操作的人员姓名。
        Returns:
            dict: 更新后的工作站状态。
        """
        if (
            type(enabled) is not bool
            or not isinstance(actor, str)
            or not actor.strip()
            or len(actor) > 100
        ):
            raise ValueError("请提供设备启用状态和操作人")
        states = self._device_states()
        if device_id not in states:
            raise ValueError("未找到设备")
        current = self.active_device_controls.get(device_id, {}).get("enabled", True)
        if enabled and states[device_id] not in ("idle", "disabled"):
            raise ConflictError("设备离线或故障，恢复后才能上线")
        if enabled == current:
            return self._state()
        if not enabled and self.engine:
            locks = self.engine.snapshot()["locks"]
            if any(lock["resource"] == device_id + ".processing" for lock in locks):
                raise ConflictError(
                    "设备资源仍被占用，请等待当前动作完成或核实后再下线"
                )
        instance = next(
            d for d in self.configuration["devices"] if d["id"] == device_id
        )
        controls = {
            **self.device_controls,
            device_id: {
                "enabled": enabled,
                "actor": actor.strip(),
                "instance_id": instance.get("instance_id"),
                "changed_at": datetime.now(timezone.utc).isoformat(),
            },
        }
        with self.panel.transaction():
            self.panel.set_meta("device_controls", controls)
        self.device_controls = controls
        self.active_device_controls[device_id] = controls[device_id]
        return self._state()

    def _tick(self):
        """
        刷新设备状态并将执行引擎的虚拟时间推进一秒。
        Args:
            无。
        Returns:
            None: 无返回值。
        """
        self._device_states()
        self.engine.tick(self.engine.now + 1)

    def _recipe_catalog(self):
        """
        合并模拟示例和已保存的流程模板。
        Args:
            无。
        Returns:
            dict: 流程记录列表及示例加载错误。
        """
        examples = self.panel.recipes(simulation=True)
        errors = self.panel.meta("seed_errors", [])
        saved = [
            record for record in self.panel.recipes() if not record.get("deleted_at")
        ]
        return {"records": [*examples, *saved], "errors": errors}

    def _guard_recipe(self, recipe_id, actor, expected):
        """
        检查操作人、模板标识和版本，防止覆盖并发修改。
        Args:
            recipe_id (str): 流程模板标识。
            actor (str): 执行本次操作的人员姓名。
            expected (int): 客户端所见的当前版本，新建时为 0。
        Returns:
            tuple: 全部模板记录、最新有效记录或 None、下一个版本号。
        """
        if not isinstance(actor, str) or not actor.strip() or len(actor) > 100:
            raise ValueError("Operator name is required")
        if type(expected) is not int or expected < 0:
            raise ValueError("Template expected_version must be a non-negative integer")
        if not isinstance(recipe_id, str) or not recipe_id.strip():
            raise ValueError("流程标识必填")
        if recipe_id.startswith("builtin_"):
            raise ValueError("内置流程请另存为新模板")
        records = self.panel.recipes()
        revisions = [
            record for record in records if record["recipe"]["id"] == recipe_id
        ]
        active = [record for record in revisions if not record.get("deleted_at")]
        latest = max(
            active, key=lambda record: record["recipe"]["version"], default=None
        )
        current_version = latest["recipe"]["version"] if latest else 0
        if revisions and not latest:
            raise ConflictError("模板已删除，请另存为新模板")
        if expected != current_version:
            raise ConflictError("模板已更新，请重新加载最新版本，或另存为新模板")
        next_version = (
            max((record["recipe"]["version"] for record in revisions), default=0) + 1
        )
        return records, latest, next_version

    def _append_recipe(self, recipe, actor, operation):
        """
        写入一个新的模板版本并记录操作信息。
        Args:
            recipe (dict): 包含样品板和动作序列的流程模板。
            actor (str): 执行本次操作的人员姓名。
            operation (str): 操作类型，如 save、copy 或 rename。
        Returns:
            dict: 含流程内容和保存信息的版本记录。
        """
        record = {
            "recipe": recipe,
            "builtin": False,
            "actor": actor,
            "saved_at": datetime.now(timezone.utc).isoformat(),
        }
        with self.panel.transaction():
            self.panel.put_recipe(record)
            self.panel.audit(actor, operation, record)
        return record

    def _save_recipe(self, payload):
        """
        校验并保存流程模板或其副本。
        Args:
            payload (dict): 流程定义、操作人、预期版本及保存方式。
        Returns:
            dict: 新增的模板版本记录。
        """
        recipe = copy.deepcopy(payload.get("recipe"))
        if not isinstance(recipe, dict):
            raise ValueError("流程配置必填")
        actor = payload.get("actor")
        _, _, version = self._guard_recipe(
            recipe.get("id"), actor, payload.get("expected_version")
        )
        recipe["version"] = version
        preview_recipe(self.cell, recipe)
        return self._append_recipe(
            recipe, actor, "copy" if payload.get("operation") == "copy" else "save"
        )

    def _rename_recipe(self, payload):
        """
        基于最新有效模板创建改名后的版本。
        Args:
            payload (dict): 模板标识、新名称、操作人及预期版本。
        Returns:
            dict: 保留原流程内容的新版本记录。
        """
        actor = payload.get("actor")
        name = payload.get("name")
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 100:
            raise ValueError("请填写流程名称（最多 100 字）")
        _, latest, version = self._guard_recipe(
            payload.get("recipe_id"), actor, payload.get("expected_version")
        )
        if not latest:
            raise ConflictError("未找到已保存模板")
        recipe = {**latest["recipe"], "name": name.strip(), "version": version}
        return self._append_recipe(recipe, actor, "rename")

    def _delete_recipe(self, payload):
        """
        按选定范围将模板版本标记为已删除。
        Args:
            payload (dict): 模板标识、所选版本、删除范围、操作人及预期版本。
        Returns:
            dict: 模板标识和已删除的版本号列表。
        """
        recipe_id, actor = payload.get("recipe_id"), payload.get("actor")
        version, scope = payload.get("version"), payload.get("scope")
        if (
            type(version) is not int
            or version < 1
            or scope not in ("version", "template")
        ):
            raise ValueError("请选择要删除的模板版本和范围")
        records, _, _ = self._guard_recipe(
            recipe_id, actor, payload.get("expected_version")
        )
        active = [
            record
            for record in records
            if record["recipe"]["id"] == recipe_id and not record.get("deleted_at")
        ]
        if not any(record["recipe"]["version"] == version for record in active):
            raise ConflictError("所选模板版本已删除，请重新选择")
        deleted = (
            {record["recipe"]["version"] for record in active}
            if scope == "template"
            else {version}
        )
        stamp = datetime.now(timezone.utc).isoformat()
        with self.panel.transaction():
            for record in active:
                if record["recipe"]["version"] in deleted:
                    record.update(deleted_at=stamp, deleted_by=actor)
                    self.panel.put_recipe(record)
            self.panel.audit(actor, "delete", payload)
        return {"recipe_id": recipe_id, "deleted_versions": sorted(deleted)}

    @staticmethod
    def _faults(scenario, workflow):
        """
        按模拟场景选择故障步骤，丢失应答时优先选择移液步骤。
        Args:
            scenario (str): 模拟场景，可选 normal、lost_ack 或 unknown。
            workflow (dict): 包含样品板、执行步骤和依赖关系的工作流。
        Returns:
            dict: 步骤标识到故障类型的映射，正常场景为空字典。
        """
        if scenario == "normal":
            return {}
        steps = workflow["steps"]
        if scenario == "lost_ack":
            candidates = [s for s in steps if s["capability"] == "liquid.transfer"] or [
                s for s in steps if s["kind"] == "process"
            ]
        else:
            candidates = [s for s in steps if s["kind"] == "transport"]
        target = (candidates or steps)[0]
        return {target["id"]: scenario}

    def _create(self, payload):
        """
        按提交键去重，校验流程并建立新的模拟批次。
        Args:
            payload (dict): 操作人、提交键、模拟场景及流程模板或工作流。
        Returns:
            dict: 更新后的工作站状态。
        """
        actor = payload.get("actor")
        key = payload.get("key")
        scenario = payload.get("scenario", "normal")
        if not isinstance(actor, str) or not actor.strip() or len(actor) > 100:
            raise ValueError("Operator name is required")
        if not isinstance(key, str) or not key.strip() or len(key) > 200:
            raise ValueError("Submission key is required")
        if scenario not in SCENARIOS:
            raise ValueError("Unknown simulation scenario")
        if "recipe" in payload and "workflow" in payload:
            raise ValueError("recipe 与 workflow 只能提交一个")
        recipe = payload.get("recipe")
        request_body = (
            {"recipe": recipe}
            if "recipe" in payload
            else {"workflow": payload.get("workflow", self.flow)}
        )
        request_hash = digest({"scenario": scenario, **request_body})
        prior = self.panel.batch_by_key(key)
        if prior:
            current = self.current and prior["session_id"] == self.current["session_id"]
            # Older batches stored the hash of the compiled recipe.
            if (
                current
                and "recipe" in payload
                and prior["request_hash"] != request_hash
            ):
                saved = self.engine.workflow()
                if saved.get("recipe") == recipe:
                    request_hash = digest({"scenario": scenario, "workflow": saved})
            if prior["request_hash"] != request_hash:
                raise ConflictError("Submission key has a different payload")
            if current:
                return self._state()
            raise ConflictError("This key belongs to a previous batch; inspect history")
        if self.engine:
            old = self.engine.snapshot()
            if old["state"] not in TERMINAL_RUN_STATES or old["locks"]:
                raise ConflictError(
                    "Finish or reconcile the current batch before starting another"
                )
        available_cell = self._available_cell()
        if "recipe" in payload:
            workflow = preview_recipe(available_cell, recipe)["workflow"]
        else:
            workflow = request_body["workflow"]
            validate(self.cell, workflow)
            require_available_route(available_cell, workflow)
        session_id = uuid4().hex
        path = self.directory / "batches" / session_id
        faults = self._faults(scenario, workflow)
        router = DeviceRouter(self.cell, path / "devices", self.registry, faults=faults)
        engine = None
        try:
            engine = Engine(self.cell, path / "runtime", router)
            run_id = engine.submit(workflow, key)
            with engine.store.transaction():
                engine.store.event(
                    engine.now,
                    "operator_submitted",
                    run_id,
                    {"actor": actor, "scenario": scenario},
                )
            record = {
                "session_id": session_id,
                "run_id": run_id,
                "key": key,
                "request_hash": request_hash,
                "scenario": scenario,
                "faults": faults,
                "workflow_name": workflow.get("name", workflow["definition_id"]),
                "workflow_version": workflow["version"],
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
            with self.panel.transaction():
                self.panel.add_batch(record)
                self.panel.set_meta("current", record)
        except BaseException:
            if engine:
                engine.close()
            router.close()
            raise
        if self.engine:
            self.engine.close()
        if self.router:
            self.router.close()
        self.engine = engine
        self.router = router
        self.current = record
        self._error = None
        self._save_summary()
        return self._state()

    def _simulation(self, action, payload):
        """
        检查版本并新增、更新或删除模拟流程。
        Args:
            action (str): 模拟流程的创建、更新或删除操作名。
            payload (dict): 操作人、预期版本及操作所需的流程信息。
        Returns:
            dict: 保存后的记录，删除时仅含流程标识。
        """
        actor, expected = payload.get("actor"), payload.get("expected_version")
        if (
            not isinstance(actor, str)
            or not 1 <= len(actor.strip()) <= 100
            or type(expected) is not int
        ):
            raise ValueError("请提供操作人和流程版本")
        recipe_id = payload.get("recipe_id")
        if action == "create_simulation":
            if expected != 0:
                raise ValueError("新建模拟流程的版本应为 0")
            recipe_id = "builtin_" + uuid4().hex[:12]
        else:
            versions = [
                r["recipe"]["version"]
                for r in self.panel.recipes(True)
                if r["recipe"]["id"] == recipe_id
            ]
            if expected not in versions:
                raise ConflictError("模拟流程已更新或删除，请重新加载")
        if action != "delete_simulation":
            recipe = payload.get("recipe")
            if not isinstance(recipe, dict):
                raise ValueError("请提供模拟流程")
            version = 1 if action == "create_simulation" else max(versions) + 1
            recipe = {**recipe, "id": recipe_id, "version": version}
            compile_recipe(self.cell, recipe)
            record = dict(recipe=recipe, builtin=True, actor=actor, saved_at=utc())
        with self.panel.transaction():
            if action != "create_simulation":
                self.panel.remove_simulation(recipe_id, expected)
            if action != "delete_simulation":
                self.panel.put_recipe(record, True)
            self.panel.audit(actor, action, dict(payload, recipe_id=recipe_id))
        return {"recipe_id": recipe_id} if action == "delete_simulation" else record

    def _draft(self, payload):
        """
        校验并保存工作站的流程编辑草稿。
        Args:
            payload (dict): 操作人、草稿操作及编辑器数据。
        Returns:
            dict: 保存成功时包含值为 True 的 saved 字段。
        """
        actor, op, data = (
            payload.get("actor"),
            payload.get("operation"),
            payload.get("data"),
        )
        if not isinstance(actor, str) or not 1 <= len(actor.strip()) <= 100:
            raise ValueError("请填写操作人")
        if op not in (
            "edit",
            "new",
            "load",
            "import",
            "export",
            "clear",
            "save",
            "copy",
        ):
            raise ValueError("草稿操作无效")
        draft = data.get("draft") if isinstance(data, dict) else None
        if (
            not isinstance(draft, dict)
            or not isinstance(draft.get("id"), str)
            or not isinstance(draft.get("name"), str)
            or not isinstance(draft.get("operations"), list)
            or not isinstance(draft.get("plates"), list)
            or any(
                not isinstance(item, dict) or not isinstance(item.get("id"), str)
                for item in draft["operations"] + draft["plates"]
            )
            or type(data.get("baseVersion")) is not int
            or type(data.get("dirty")) is not bool
        ):
            raise ValueError("草稿格式无效")
        with self.panel.transaction():
            self.panel.set_meta("draft", data)
            if op != "edit":
                self.panel.audit(actor, op, data)
        return {"saved": True}

    def _dispatch(self, action, payload):
        """
        在工作线程内分派查询、配置变更和批次控制请求。
        Args:
            action (str): 服务操作名称。
            payload (dict): 该操作的请求字段，批次控制时会取出运行标识。
        Returns:
            dict、list 或 None: 请求对应的状态、操作结果、查询列表或空结果。
        """
        if action == "register_listener":
            with self.panel.transaction():
                self.panel.set_meta("http_listener", payload)
            return
        if action == "bootstrap":
            return {
                "workcell": self.workcell_view,
                "workflow": self.flow,
                "driver_keys": self.registry.keys(),
                "mode": "simulation",
                "operation_catalog": operation_catalog(self.cell),
                "default_recipe": self._starter_recipe(),
                "draft": self.panel.meta("draft"),
                "custom_actions": self.panel.meta("custom_actions", []),
                "device_profiles": profile_options(self.example_cell),
                "workcell_revision": self.workcell_revision,
            }
        if action == "simulations":
            return self.panel.recipes(True, payload.get("q", ""))
        if action in ("create_simulation", "update_simulation", "delete_simulation"):
            return self._simulation(action, payload)
        if action == "draft":
            return self.panel.meta("draft")
        if action == "save_draft":
            return self._draft(payload)
        if action == "devices":
            q = payload.get("q", "").casefold()
            return [
                d
                for d in self._state()["devices"]
                if q in json.dumps(d, ensure_ascii=False).casefold()
                and (not payload.get("state") or d["status"] == payload["state"])
            ]
        if action == "recipes":
            return self._recipe_catalog()["records"]
        if action == "recipe_catalog":
            return self._recipe_catalog()
        if action == "save_recipe":
            return self._save_recipe(payload)
        if action == "rename_recipe":
            return self._rename_recipe(payload)
        if action == "delete_recipe":
            return self._delete_recipe(payload)
        if action == "preview_recipe":
            return preview_recipe(self._available_cell(), payload.get("recipe"))
        if action == "save_custom_action":
            step = payload.get("step")
            validate_custom_action(self.cell, step)
            with self.panel.transaction():
                actions = self.panel.meta("custom_actions", [])
                if any(a["id"] == step["id"] for a in actions):
                    raise ConflictError("动作编号已存在")
                self.panel.set_meta("custom_actions", [*actions, step])
            return {"step": step}
        if action == "validate_custom_action":
            custom_action = payload.get("step")
            validate_custom_action(self.cell, custom_action)
            return {"step": custom_action}
        if action == "set_device_enabled":
            return self._set_device_enabled(**payload)
        if action == "device":
            return self._device(**payload)
        if action == "debug_device":
            return self._debug_device(**payload)
        if action in ("create_device", "update_device", "delete_device"):
            return self._change_device(action.removesuffix("_device"), **payload)
        if action == "state":
            return self._state()
        if action in ("history", "events", "live_alarms", "alarm_history"):
            return self.panel.query(
                action, self.current and self.current["session_id"], **payload
            )
        if action == "drivers":
            return (
                self.router.describe()
                if self.router
                else [{"driver": k} for k in self.registry.keys()]
            )
        if action == "create":
            return self._create(payload)
        target_run = payload.pop("run_id", None)
        if target_run is not None and (
            not self.current or target_run != self.current["run_id"]
        ):
            raise BatchNotFoundError("Batch is no longer the active batch")
        if not self.engine:
            raise ConflictError("Create a batch first")
        if action == "tick":
            self._tick()
        elif action in (
            "pause",
            "resume",
            "cancel",
            "terminate",
            "acknowledge_alarm",
            "resolve",
            "handle_fault",
        ):
            getattr(self.engine, action)(**payload)
            if action in ("cancel", "terminate", "handle_fault") or payload.get(
                "decision"
            ) in ("retry", "abandon", "end"):
                self._error = None
        elif action == "recover":
            with self.engine.store.transaction():
                self.engine._guard(
                    payload.get("actor"), payload.get("expected_version")
                )
                self.engine.store.event(
                    self.engine.now,
                    "operator_recheck",
                    self.current["run_id"],
                    {"actor": payload["actor"]},
                )
            self.engine.recover()
            self._error = None
        else:
            raise ValueError("Unknown service action")
        self._save_summary()
        return self._state()

    def close(self):
        """
        请求工作线程退出并等待控制器关闭。
        Args:
            无。
        Returns:
            None: 无返回值。
        """
        if self._closed:
            return
        if self.thread.is_alive():
            self.call("close")
            self.thread.join(20)
            if self.thread.is_alive():
                raise RuntimeError("Controller did not shut down")
        self._closed = True
