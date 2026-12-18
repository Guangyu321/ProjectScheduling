"""Verify device evidence, update plate positions and release reservations."""

import json
import math

from sqlalchemy import func

from ..persistence.models import Alarm, Command, Lock, Plate, RecoveryCase, Run, Step
from ..core.serialization import encode


class Reconciliation:
    def _block(self, command, step, reason):
        """
        将无法确认的命令和步骤标记为阻塞，记录报警并保留资源锁。
        Args:
            command (Row): 从账本读取的命令记录。
            step (dict): 包含设备、样品板和动作参数的步骤定义。
            reason (str): 命令无法完成确认的原因。
        Returns:
            None: 无返回值。
        """
        with self.store.transaction() as db:
            prior = db.one(
                Command, Command.id == command["id"], columns=(Command.state,)
            )[0]
            db.change(Command, Command.id == command["id"], state="blocked")
            db.change(Step, Step.id == step["id"], state="blocked")
            db.change(Run, state="blocked")
            if self.store.meta("control_intent") != "cancel":
                self.store.set_meta("control_intent", "pause")
            db.block_command(command["id"], reason)
            if step["kind"] == "transport":
                db.change(Plate, Plate.id == step["plate_id"], certainty="unknown")

            if prior != "blocked":
                self.store.event(
                    self.now,
                    "blocked",
                    step["id"],
                    {"command_id": command["id"], "reason": reason},
                )

    def _complete(self, command, step, evidence):
        """
        校验完成时间、样品板及动作结果，凭据无效时阻塞步骤。
        Args:
            command (Row): 从账本读取的命令记录。
            step (dict): 包含设备、样品板和动作参数的步骤定义。
            evidence (dict): 包含结束时间和动作结果的完成凭据。
        Returns:
            None: 无返回值。
        """
        result = evidence.get("result", {})
        if not isinstance(result, dict):
            self._block(command, step, "Invalid completion evidence")
            return
        ended = evidence.get("ended")
        valid = (
            result.get("plate_id") == step["plate_id"]
            and result.get("step_id") == step["id"]
            and type(ended) in (int, float)
            and math.isfinite(ended)
            and command["started"] <= ended <= self.now
        )
        if step["kind"] == "transport":
            valid = valid and result.get("confirmed_location") == step["target"]
        if step["capability"] == "identity.scan":
            valid = (
                valid
                and result.get("barcode") == step["parameters"]["expected_barcode"]
            )
        if not valid:
            self._block(command, step, "Invalid completion evidence")
            return
        with self.store.transaction():
            self._apply_completion(command, step, evidence)

    def _apply_completion(self, command, step, evidence):
        # Caller holds the transaction, including operator evidence when manual.
        """
        在事务中写入完成结果，核对转运位置并释放已完成命令的资源。
        Args:
            command (Row): 从账本读取的命令记录。
            step (dict): 包含设备、样品板和动作参数的步骤定义。
            evidence (dict): 包含结束时间和动作结果的完成凭据。
        Returns:
            None: 无返回值。
        """
        db = self.store.db
        ended = evidence["ended"]
        result = evidence["result"]
        if step["kind"] == "transport":
            plate = db.one(
                Plate, Plate.id == step["plate_id"], columns=(Plate.location,)
            )
            if plate["location"] != step["source"] or not self._position_has_capacity(
                db, step["target"], step["plate_id"]
            ):
                raise RuntimeError(
                    "Persisted plate positions contradict reserved transport"
                )
            self.store.move_plate(step["plate_id"], step["target"])
        db.change(
            Command,
            Command.id == command["id"],
            state="succeeded",
            ended=ended,
            result=encode(result),
        )
        db.change(Step, Step.id == step["id"], state="succeeded")
        db.remove(Lock, Lock.command_id == command["id"])
        db.change(Alarm, Alarm.command_id == command["id"], state="resolved")
        self.store.event(
            self.now,
            "step_succeeded",
            step["id"],
            {"command_id": command["id"], "result": result, "actual_end": ended},
        )

        case = db.one(
            RecoveryCase,
            RecoveryCase.command_id == command["id"],
            columns=(RecoveryCase.state,),
        )
        if case and case["state"] == "open" and not result.get("manual_observation"):
            self.store.event(self.now, "recovery_device_verified", command["id"])
        db.change(
            RecoveryCase,
            RecoveryCase.command_id == command["id"],
            state="resolved",
            decision=func.coalesce(RecoveryCase.decision, "device_verified"),
        )

    def _position_has_capacity(self, db, location, plate_id):
        """
        排除当前样品板后检查目标板位是否还有容量。
        Args:
            db (Database): 当前事务使用的数据库连接。
            location (str): 目标板位标识。
            plate_id (str): 样品板唯一标识。
        Returns:
            bool: 目标板位未满或容量不限时为 True。
        """
        others = db.rows(
            Plate,
            Plate.location == location,
            Plate.id != plate_id,
            columns=(Plate.location,),
        )
        return self.scheduler.has_capacity(
            location, (row["location"] for row in others)
        )

    def _poll(self):
        """
        轮询已发出的命令，按设备反馈确认完成或处理不确定状态。
        Args:
            无。
        Returns:
            None: 无返回值。
        """
        db = self.store.db
        commands = db.rows(
            Command,
            Command.state.not_in(("succeeded", "not_started", "cancelled")),
            order_by=(Command.started, Command.id),
        )
        for command in commands:
            step = json.loads(
                db.one(Step, Step.id == command["step_id"], columns=(Step.body,))[0]
            )
            try:
                evidence = self.simulator.query(command["id"], self.now)
            except Exception as exc:
                self._block(command, step, f"Query failed: {type(exc).__name__}: {exc}")
                continue
            if not isinstance(evidence, dict):
                self._block(command, step, "Malformed device evidence")
                continue
            state = evidence.get("state")
            if state == "succeeded":
                self._complete(command, step, evidence)
            elif (
                state == "running" and self.now - command["started"] < step["timeout_s"]
            ):
                with self.store.transaction():
                    db.change(Command, Command.id == command["id"], state="running")
                    db.change(Step, Step.id == step["id"], state="running")
                    db.change(
                        Alarm, Alarm.command_id == command["id"], state="resolved"
                    )
                    db.change(
                        RecoveryCase,
                        RecoveryCase.command_id == command["id"],
                        state="resolved",
                        decision="device_running",
                    )
                    if command["state"] != "running":
                        self.store.event(
                            self.now,
                            "command_reconciled",
                            step["id"],
                            {"command_id": command["id"], "state": "running"},
                        )
            else:
                self._block(
                    command,
                    step,
                    (
                        "Execution deadline exceeded"
                        if state == "running"
                        else "Physical outcome unknown"
                    ),
                )
        self._refresh_run()
