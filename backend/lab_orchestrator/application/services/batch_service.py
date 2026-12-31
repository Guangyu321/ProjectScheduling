"""Batch submission, restart handling and scheduling."""

from datetime import datetime, timezone

from ...core.exceptions import ResourceNotFoundError
from ...devices.drivers import DeviceRouter
from ...execution.controls import ConflictError, TERMINAL_RUN_STATES
from ...execution.engine import Engine
from ...persistence.storage import Store, digest
from ...workflows.validation import require_available_route, validate
from ..station import Station
from ..run_group import Batch
from .alarm_service import AlarmService
from .history_service import HistoryService
from .preview import PreviewPlan

SCENARIOS = {
    "normal": {},
    "lost_ack": {"plate_01.pipette": "lost_ack"},
    "unknown": {"plate_01.move_to_scan": "unknown"},
}


class BatchNotFoundError(ResourceNotFoundError):
    """A queued control targets a batch other than the active one."""


class BatchService:
    def __init__(self, station: Station, history: HistoryService, alarms: AlarmService):
        """
        为批次管理服务绑定工作站、历史记录及报警处理服务。
        Args:
            station (Station): 控制线程持有的工作站及其当前批次。
            history (HistoryService): 负责保存批次摘要的服务。
            alarms (AlarmService): 负责处理报警和恢复的服务。
        Returns:
            None: 无返回值。
        """
        self.station = station
        self.history = history
        self.alarms = alarms

    def reserve_submission_key(self):
        """由工作站控制线程预留提交键，重试由调用方复用原键。"""
        panel = self.station.panel
        with panel.transaction():
            number = panel.meta("last_submit_number", 0) + 1
            while panel.batch_by_key(f"submit_{number:06d}") is not None:
                number += 1
            panel.set_meta("last_submit_number", number)
        return {"key": f"submit_{number:06d}"}

    def _reserve_run_ids(self):
        panel = self.station.panel
        with panel.transaction():
            number = panel.meta("last_run_number", 0) + 1
            while panel.has_session(f"session_{number:06d}"):
                number += 1
            panel.set_meta("last_run_number", number)
        return f"run_{number:06d}", f"session_{number:06d}"

    def restore(self):
        """
        重启时重新打开批次组，终止未结束的模拟批次并恢复原选中项。
        Args:
            无。
        Returns:
            None: 无返回值。
        """
        selected = self.station.current
        if not selected:
            return
        for record in self.station.panel.meta("batch_group", [selected]):
            batch = self._open(record)
            self.station.group.add(batch)
            self.station.focus(batch)
            if batch.engine.run_state() not in TERMINAL_RUN_STATES:
                batch.engine.terminate(actor="system:service-restart")
            self.history.save_summary(batch)
        self.station.focus(self.station.group.members[selected["run_id"]])

    def select(self, run_id):
        """
        从并行组中选择操作对象并持久化当前批次记录。
        Args:
            run_id (str): 目标批次的运行标识。
        Returns:
            dict: 操作完成后的工作站状态。
        """
        batch = self.station.group.members.get(run_id)
        if batch is None:
            raise BatchNotFoundError("该批次不在当前并行组")
        with self.station.panel.transaction():
            self.station.panel.set_meta("current", batch.record)
        self.station.focus(batch)
        return self.station.state()

    def _open(self, record):
        """
        按批次记录恢复设备路由和执行引擎。
        Args:
            record (dict): 包含会话标识和模拟场景的批次记录。
        Returns:
            Batch: 包含原批次记录、执行引擎和设备路由的批次实例。
        """
        path = self.station.directory / "batches" / record["session_id"]
        with_config = Store(path / "runtime")
        try:
            batch_cell = with_config.meta("workcell", self.station.cell)
        finally:
            with_config.close()
        router = DeviceRouter(
            batch_cell,
            path / "devices",
            self.station.registry,
            faults=record.get("faults", SCENARIOS[record["scenario"]]),
        )
        try:
            engine = Engine(batch_cell, path / "runtime", router)
        except BaseException:
            router.close()
            raise
        return Batch(record, engine, router)

    def auto_tick(self):
        """
        尝试自动推进并行批次，捕获运行异常以便控制台显示。
        Args:
            无。
        Returns:
            bool: 有批次推进或产生需发布的错误时为 True。
        """
        if not self.station.engine or self.station.error:
            return False
        try:
            return self._tick()
        except Exception as exc:
            self.station.error = f"{type(exc).__name__}: {exc}"
            return True

    def _tick(self):
        """
        按轮转顺序将可推进的批次推进到统一虚拟时刻并更新摘要。
        Args:
            无。
        Returns:
            bool: 本轮至少有一个可推进的批次时为 True。
        """
        group = self.station.group
        ready = [b for b in group.order() if b.engine.should_advance()]
        if not ready:
            return False
        self.station.device_states()
        now = max(b.engine.now for b in group.members.values()) + 1
        for batch in ready:
            group.prepare(batch.engine)
            batch.engine.tick(now)
            self.history.save_summary(batch)
        return True

    def control(self, action, payload):
        """
        核对控制目标，执行时钟、批次或报警操作并保存摘要。
        Args:
            action (str): 请求的服务操作名称。
            payload (dict): 与本次操作对应的请求字段。
        Returns:
            dict: 操作完成后的工作站状态。
        """
        target_run = payload.pop("run_id", None)
        if target_run is not None and (
            not self.station.current or target_run != self.station.current["run_id"]
        ):
            raise BatchNotFoundError("Batch is no longer the active batch")
        if not self.station.engine:
            raise ConflictError("Create a batch first")
        self.station.group.prepare(self.station.engine)
        snapshot = None
        if action == "tick":
            self._tick()
            return self.station.state()
        elif action in ("pause", "resume", "cancel", "terminate"):
            snapshot = getattr(self.station.engine, action)(**payload)
            if action in ("cancel", "terminate"):
                self.station.error = None
        elif action in self.alarms.CONTROL_ACTIONS:
            snapshot = self.alarms.control(action, payload)
        else:
            raise ValueError("Unknown service action")
        self.history.save_summary()
        return self.station.state(snapshot)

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

    def create(self, payload, preview=None):
        """
        按提交键去重，必要时先返回预演计划，校验后创建模拟批次。
        Args:
            payload (dict): 提交键、操作人、模拟场景和流程定义。
            preview (PreviewPlan 或 None): 已执行的预演计划，尚未完成预演时为空，默认为 None。
        Returns:
            dict 或 PreviewPlan: 新建或复用的批次状态，或提交前需执行的预演计划。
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
            else {"workflow": payload.get("workflow", self.station.flow)}
        )
        request_hash = digest({"scenario": scenario, **request_body})
        prior = self.station.panel.batch_by_key(key)
        if prior:
            current = (
                self.station.current
                and prior["session_id"] == self.station.current["session_id"]
            )
            # Older batches stored the hash of the compiled recipe.
            if (
                current
                and "recipe" in payload
                and prior["request_hash"] != request_hash
            ):
                saved = self.station.engine.workflow()
                if saved.get("recipe") == recipe:
                    request_hash = digest({"scenario": scenario, "workflow": saved})
            if prior["request_hash"] != request_hash:
                raise ConflictError("Submission key has a different payload")
            if current:
                return self.station.state()
            if prior["run_id"] in self.station.group.members:
                return self.station.state(
                    batch=self.station.group.members[prior["run_id"]]
                )
            raise ConflictError("This key belongs to a previous batch; inspect history")
        group = self.station.group
        joining = not group.finished()
        if joining and payload.get("parallel") is not True:
            raise ConflictError(
                "Finish or reconcile the current batch before starting another"
            )
        if joining and (
            self.station.error
            or any(b.engine.run_state() == "blocked" for b in group.members.values())
        ):
            raise ConflictError("请先核实工作站异常，再加入并行批次")
        available_cell = self.station.available_cell()
        planned_times = {}
        if "recipe" in payload:
            if preview is None:
                return PreviewPlan(available_cell, recipe)
            workflow = preview.checked_workflow(available_cell, recipe)
            # Reuse submission validation without scheduling another preview.
            planned_times = {
                row["step_id"]: (row["started"], row["ended"])
                for row in preview.report["timeline"]
            }
        else:
            workflow = request_body["workflow"]
            if workflow is None:
                raise ValueError("当前工作站没有默认流程，请先编排或导入流程再创建批次")
            validate(self.station.cell, workflow)
            require_available_route(available_cell, workflow)
        if joining:
            group.check_admission(workflow)
        run_id, session_id = self._reserve_run_ids()
        path = self.station.directory / "batches" / session_id
        faults = self._faults(scenario, workflow)
        router = DeviceRouter(
            self.station.cell, path / "devices", self.station.registry, faults=faults
        )
        engine = None
        try:
            engine = Engine(self.station.cell, path / "runtime", router)
            if joining:
                engine.tick(max(b.engine.now for b in group.members.values()))
            run_id = engine.submit(workflow, key, run_id=run_id)
            engine.record_submission(run_id, actor, scenario)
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
            with self.station.panel.transaction():
                records = [b.record for b in group.members.values()] if joining else []
                self.station.panel.set_meta("batch_group", [*records, record])
                self.station.panel.add_batch(record)
                self.station.panel.set_meta("current", record)
        except BaseException:
            if engine:
                engine.close()
            router.close()
            raise
        batch = Batch(record, engine, router, planned_times)
        if not joining:
            group.close()
        group.add(batch)
        self.station.focus(batch)
        self.station.error = None
        self.history.save_summary()
        return self.station.state()
