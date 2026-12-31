"""Single-writer, virtual-time execution kernel for the simulation milestone."""

from ..persistence.models import Command, Lock, Plate, Run, Step
from .dispatch import Dispatch
from .reconciliation import Reconciliation
from .snapshots import Snapshots
import copy
import json
import math
from pathlib import Path
from uuid import uuid4
from ..persistence.storage import Store, digest, encode
from .controls import Controls, TERMINAL_RUN_STATES
from .scheduler import SATISFIED_STEP_STATES, Scheduler
from ..workflows.validation import validate


class Engine(Controls, Dispatch, Reconciliation, Snapshots):
    """One database contains one batch; multiple plates within it may run concurrently.

    The caller owns the simulator and must close it separately. This synchronous
    virtual-time API is deliberately not a real-device driver execution loop.
    """

    def __init__(self, workcell, db_path, simulator):
        """
        创建调度器并打开独立的控制器账本，核对工作站配置后恢复虚拟时间。
        Args:
            workcell (dict): 工作站的设备、板位、资源和转运配置。
            db_path (str 或 Path): 控制器逻辑路径，需与设备账本分开。
            simulator (Simulator 或 DeviceRouter): 接收命令并提供查询结果的模拟执行端。
        Returns:
            None: 无返回值。
        """
        if Path(db_path).resolve() == getattr(simulator, "path", None):
            raise ValueError("Device ledger and controller database must be separate")
        self.cell = copy.deepcopy(workcell)
        self.scheduler = Scheduler(self.cell)
        self.simulator = simulator
        self._latest = None
        self.store = Store(db_path)
        try:
            prior = self.store.meta("workcell_hash")
            if prior is not None and prior != digest(self.cell):
                raise ValueError("Stored workcell differs from supplied configuration")
            with self.store.transaction():
                self.store.set_meta("workcell_hash", digest(self.cell))
                self.store.set_meta("workcell", self.cell)
            self.now = self.store.meta("now", 0.0)
        except BaseException:
            self.close()
            raise

    def submit(self, workflow, key, *, run_id=None):
        """
        校验并持久化批次，相同提交键和内容复用原批次。
        Args:
            workflow (dict): 包含样品板、执行步骤和依赖关系的工作流。
            key (str): 用于识别重复提交的幂等键。
            run_id (str 或 None): 工作站分配的批次编号，独立预演和演示默认使用 UUID。
        Returns:
            str: 新建或已有的批次运行标识。
        """
        validate(self.cell, workflow)
        if not isinstance(key, str) or not key.strip():
            raise ValueError("A non-empty idempotency key is required")
        body_hash = digest(workflow)
        with self.store.transaction() as db:
            prior = db.one(Run, Run.request_key == key)
            if prior:
                if prior["payload_hash"] != body_hash:
                    raise ValueError("Idempotency key payload conflict")
                return prior["id"]
            if db.one(Run, columns=(Run.id,)):
                raise ValueError(
                    "v0.1 supports one batch per database; use a new database for another batch"
                )
            if run_id is None:
                run_id = str(uuid4())
            db.add(
                Run,
                id=run_id,
                request_key=key,
                payload_hash=body_hash,
                body=encode(workflow),
                state="running",
            )
            for step in workflow["steps"]:
                db.add(
                    Step,
                    id=step["id"],
                    run_id=run_id,
                    body=encode(step),
                    state="pending",
                )
            for order, plate in enumerate(workflow["plates"], start=1):
                db.add(
                    Plate,
                    id=plate["id"],
                    location=plate["initial_location"],
                    certainty="known",
                    position_order=order,
                )
            self.store.event(
                self.now,
                "run_submitted",
                run_id,
                {
                    "definition_id": workflow["definition_id"],
                    "version": workflow["version"],
                },
            )
        return run_id

    def _refresh_run(self):
        """
        根据步骤状态和控制意图更新批次状态并记录状态变化。
        Args:
            无。
        Returns:
            None: 无返回值。
        """
        db = self.store.db
        run = db.one(Run, columns=(Run.id, Run.state))
        if not run:
            return
        if run["state"] in TERMINAL_RUN_STATES:
            return
        states = [r[0] for r in db.rows(Step, columns=(Step.state,))]
        intent = self.store.meta("control_intent", "run")
        active = any(s in ("dispatching", "running", "reconciling") for s in states)
        if "blocked" in states:
            state = "blocked"
        elif intent == "cancel":
            state = "cancelling" if active else "cancelled"
        elif all(s in (*SATISFIED_STEP_STATES, "abandoned") for s in states):
            state = "succeeded" if all(s == "succeeded" for s in states) else "partial"
        elif intent == "pause":
            state = "pausing" if active else "paused"
        elif self.store.meta("scheduling_blocked", False):
            state = "blocked"
        else:
            state = "running"
        if state != run["state"]:
            with self.store.transaction():
                db.change(Run, state=state)
                self.store.event(self.now, "run_" + state, run["id"])

    def tick(self, now):
        """
        将虚拟时间推进到指定时刻，核实在途命令后派发就绪步骤。
        Args:
            now (float): 目标虚拟时间，单位为秒，必须有限且不早于当前时刻。
        Returns:
            None: 无返回值。
        """
        if type(now) not in (int, float) or not math.isfinite(now) or now < self.now:
            raise ValueError("Virtual time must be finite and monotonic")
        self.now = float(now)
        with self.store.transaction():
            self.store.set_meta("now", self.now)
        self._poll()
        self._dispatch_ready()

    def record_submission(self, run_id, actor, scenario):
        """
        在事务内记录批次提交人和模拟场景。
        Args:
            run_id (str): 目标批次的运行标识。
            actor (str): 提交操作的人员姓名。
            scenario (str): 本次运行选用的模拟场景。
        Returns:
            None: 无返回值。
        """
        with self.store.transaction():
            self.store.event(
                self.now,
                "operator_submitted",
                run_id,
                {"actor": actor, "scenario": scenario},
            )

    def recheck(self, actor, expected_version=None):
        """
        核对控制版本并记录人工复查操作，再按原命令标识查询设备。
        Args:
            actor (str): 提交操作的人员姓名。
            expected_version (int 或 None): 操作人所见的控制版本，省略时跳过版本比对，默认为 None。
        Returns:
            None: 无返回值。
        """
        with self.store.transaction():
            run = self._guard(actor, expected_version)
            self.store.event(self.now, "operator_recheck", run["id"], {"actor": actor})
        self.recover()

    def resource_state(self):
        """
        读取供并行批次共享的资源占用信息。
        Args:
            无。
        Returns:
            tuple: 排除样品板专用锁的资源集合及当前板位列表。
        """
        db = self.store.db
        locks = {
            row["resource"]
            for row in db.rows(Lock, columns=(Lock.resource,))
            if not row["resource"].startswith("plate:")
        }
        positions = [
            row["location"] for row in db.rows(Plate, columns=(Plate.location,))
        ]
        return locks, positions

    def should_advance(self):
        """
        判断批次是否需要推进时钟或继续核实取消中的在途动作。
        Args:
            无。
        Returns:
            bool: 仍需执行调度或核实动作时为 True。
        """
        state = self.run_state()
        if state in ("running", "pausing", "cancelling"):
            return True
        return bool(
            state == "blocked"
            and self.store.meta("control_intent") == "cancel"
            and self.store.db.one(
                Step,
                Step.state.in_(("dispatching", "running", "reconciling")),
                columns=(Step.id,),
            )
        )

    def has_plate_at(self, locations):
        """
        检查一组板位中是否仍有样品板。
        Args:
            locations (Iterable[str]): 待检查的板位标识。
        Returns:
            bool: 至少一个指定板位被占用时为 True。
        """
        return bool(
            self.store.db.one(Plate, Plate.location.in_(locations), columns=(Plate.id,))
        )

    def is_resource_locked(self, resource):
        """
        检查当前批次是否持有指定资源的锁。
        Args:
            resource (str): 调度资源唯一标识。
        Returns:
            bool: 资源锁记录存在时为 True。
        """
        return bool(
            self.store.db.one(Lock, Lock.resource == resource, columns=(Lock.resource,))
        )

    def timeline_commands(self):
        """
        按开始时间和步骤标识读取时间线所需的命令数据。
        Args:
            无。
        Returns:
            list: 含步骤、起止时间和状态的记录列表。
        """
        return self.store.db.rows(
            Command,
            order_by=(Command.started, Command.step_id),
            columns=(Command.step_id, Command.started, Command.ended, Command.state),
        )

    def recover(self):
        """
        按已有命令标识查询设备以恢复状态，避免重复派发结果未知的动作。
        Args:
            无。
        Returns:
            None: 无返回值。
        """
        with self.store.transaction():
            self.store.event(self.now, "recovery_started", "station")
        self._poll()

    def run_state(self):
        """
        读取当前批次的运行状态。
        Args:
            无。
        Returns:
            str: 批次状态，尚未提交时为 empty。
        """
        # 终态不可恢复，新批次总是使用独立引擎。空闲定时器无需再查库。
        if self._latest and self._latest["state"] in TERMINAL_RUN_STATES:
            return self._latest["state"]
        run = self.store.db.one(Run, columns=(Run.state,))
        return run["state"] if run else "empty"

    def can_replace(self):
        """
        更换批次或设备配置前检查批次是否结束且资源锁已全部释放。
        Args:
            无。
        Returns:
            bool: 批次达到终态并且没有遗留锁时为 True。
        """
        return self.run_state() in TERMINAL_RUN_STATES and not self.store.db.one(
            Lock, columns=(Lock.resource,)
        )

    def workflow(self):
        """
        读取并解码当前批次保存的工作流。
        Args:
            无。
        Returns:
            dict 或 None: 工作流定义，没有批次时返回 None。
        """
        run = self.store.db.one(Run, columns=(Run.body,))
        return json.loads(run["body"]) if run else None

    def inspect_schedule(self, snapshot, *, service_error=None, workflow=None):
        """
        依据快照分析各步骤的就绪状态和等待原因。
        Args:
            snapshot (dict): 包含步骤、资源锁和板位信息的批次快照。
            service_error (str 或 None): 服务错误信息，存在错误时阻止运行中批次显示为可派发，默认为 None。
            workflow (dict 或 None): 已读取的当前流程，包含自动分配后的路线。
        Returns:
            list: 每个步骤的调度状态、阻塞原因和等待对象。
        """
        states = {step["id"]: step["state"] for step in snapshot["steps"]}
        if workflow is None:
            workflow = self.workflow()
        steps = {step["id"]: step for step in (workflow or {}).get("steps", [])}
        definitions = (
            steps[key] for key, state in states.items() if state == "pending"
        )
        run_state = (
            "error"
            if service_error and snapshot["state"] == "running"
            else snapshot["state"]
        )
        return self.scheduler.inspect(
            definitions,
            states,
            run_state=run_state,
            locks=snapshot["locks"],
            positions=snapshot["positions"],
            certainty=snapshot["certainty"],
            routes=self.scheduler.automatic_routes(workflow),
        )

    def run_until_complete(self, max_ticks=10000):
        """
        按一秒间隔推进模拟，达到步数上限仍未结束时抛出超时异常。
        Args:
            max_ticks (int): 允许执行的最大时钟步数，必须为正整数，默认为 10000。
        Returns:
            dict: 批次结束、暂停或阻塞时的状态快照。
        """
        if type(max_ticks) is not int or max_ticks <= 0:
            raise ValueError("max_ticks must be a positive integer")
        run = self.store.db.one(Run, columns=(Run.id,))
        if not run:
            raise ValueError("Submit a workflow first")
        for _ in range(max_ticks):
            self.tick(self.now)
            if self.run_state() in (*TERMINAL_RUN_STATES, "blocked", "paused"):
                return self.snapshot()
            active = self.store.db.one(
                Command,
                Command.state.in_(("dispatching", "running", "reconciling")),
                columns=(Command.id,),
            )
            if not active:
                with self.store.transaction():
                    self.store.set_meta("scheduling_blocked", True)
                    self.store.db.change(Run, state="blocked")
                    self.store.event(
                        self.now,
                        "scheduling_blocked",
                        run["id"],
                        {
                            "reason": "No runnable step: resource, occupancy or device state conflict"
                        },
                    )
                return self.snapshot()
            next_time = self.now + 1
            with self.store.transaction():
                self.store.set_meta("now", next_time)
            self.now = next_time
        raise TimeoutError("Simulation tick budget exhausted; durable state retained")

    def summary(self):
        """
        汇总批次进度并附加当前虚拟时间。
        Args:
            无。
        Returns:
            dict: 批次状态、成功步骤数、总步骤数和模拟时间。
        """
        return {**self.store.db.run_summary(), "sim_time": self.now}

    def close(self):
        """
        释放控制器连接和独占锁，设备动作保持其原有状态。
        Args:
            无。
        Returns:
            None: 无返回值。
        """
        self.store.close()
