"""Durable operator controls; mutations share the engine's transaction boundary."""

import json
from ..persistence.storage import encode

TERMINAL_RUN_STATES = ("succeeded", "partial", "cancelled")


class ConflictError(ValueError):
    """The submitted state version or transition is no longer applicable."""


class Controls:
    def _guard(self, actor, expected_version=None):
        """
        检查操作人、控制版本和批次是否有效。
        Args:
            actor (str): 执行本次操作的人员姓名。
            expected_version (int 或 None): 操作人所见的控制版本，省略时跳过版本比对，默认为 None。
        Returns:
            Row: 当前批次的数据库记录。
        """
        if not isinstance(actor, str) or not actor.strip() or len(actor) > 100:
            raise ValueError("Operator name is required (maximum 100 characters)")
        if expected_version is not None:
            if type(expected_version) is not int or expected_version != self._version():
                raise ConflictError(
                    "State changed; refresh before submitting this action"
                )
        run = self.store.db.execute(
            "SELECT * FROM runs WHERE scope_id=@scope_id"
        ).fetchone()
        if not run:
            raise ConflictError("No batch has been submitted")
        return run

    def _version(self):
        # Operator decisions and recovery changes invalidate forms; routine
        # command progress must not make pause/cancel race every scheduler tick.
        """
        取最近一次影响控制操作的事件序号作为版本。
        Args:
            无。
        Returns:
            int: 当前控制版本，没有相关事件时为 0。
        """
        kinds = (
            "run_submitted",
            "operator_submitted",
            "pause_requested",
            "resume_requested",
            "cancel_requested",
            "run_terminated",
            "alarm_acknowledged",
            "recovery_resolved",
            "recovery_device_verified",
            "blocked",
            "command_reconciled",
            "run_succeeded",
            "run_partial",
            "run_cancelled",
            "operator_recheck",
            "scheduling_blocked",
        )
        placeholders = ",".join("%s" for _ in kinds)
        return self.store.db.execute(
            f"SELECT COALESCE(MAX(seq),0) FROM events WHERE scope_id=@scope_id AND kind IN ({placeholders})",
            kinds,
        ).fetchone()[0]

    def pause(self, *, actor, expected_version=None):
        """
        暂停派发新步骤，允许已发出的命令继续核实结果。
        Args:
            actor (str): 执行本次操作的人员姓名。
            expected_version (int 或 None): 操作人所见的控制版本，省略时跳过版本比对，默认为 None。
        Returns:
            dict: 处理后的批次状态快照。
        """
        with self.store.transaction():
            run = self._guard(actor, expected_version)
            if (
                run["state"] in TERMINAL_RUN_STATES
                or self.store.meta("control_intent", "run") == "cancel"
            ):
                raise ConflictError("This batch cannot be paused")
            self.store.set_meta("control_intent", "pause")
            self.store.event(self.now, "pause_requested", run["id"], {"actor": actor})
        self._refresh_run()
        return self.snapshot()

    def resume(self, *, actor, expected_version=None):
        """
        确认不确定命令均已核实后恢复调度。
        Args:
            actor (str): 执行本次操作的人员姓名。
            expected_version (int 或 None): 操作人所见的控制版本，省略时跳过版本比对，默认为 None。
        Returns:
            dict: 处理后的批次状态快照。
        """
        with self.store.transaction() as db:
            run = self._guard(actor, expected_version)
            if (
                run["state"] not in ("paused", "pausing")
                or self.store.meta("control_intent") == "cancel"
            ):
                raise ConflictError("Only a paused or pausing batch may resume")
            if db.execute(
                "SELECT 1 FROM recovery_cases WHERE scope_id=@scope_id AND state='open'"
            ).fetchone():
                raise ConflictError("Resolve open recovery cases first")
            if db.execute(
                "SELECT 1 FROM steps WHERE scope_id=@scope_id AND state='blocked'"
            ).fetchone():
                raise ConflictError("Uncertain actions still hold resources")
            self.store.set_meta("control_intent", "run")
            self.store.set_meta("scheduling_blocked", False)
            self.store.event(self.now, "resume_requested", run["id"], {"actor": actor})
        self._refresh_run()
        return self.snapshot()

    def cancel(self, *, actor, reason, expected_version=None):
        """
        取消未开始的步骤，保留尚未核实的设备命令。
        Args:
            actor (str): 执行本次操作的人员姓名。
            reason (str): 操作人填写的处理原因。
            expected_version (int 或 None): 操作人所见的控制版本，省略时跳过版本比对，默认为 None。
        Returns:
            dict: 处理后的批次状态快照。
        """
        if not isinstance(reason, str) or not reason.strip() or len(reason) > 2000:
            raise ValueError("Cancellation reason is required")
        with self.store.transaction() as db:
            run = self._guard(actor, expected_version)
            if run["state"] in TERMINAL_RUN_STATES:
                raise ConflictError("The batch has already ended")
            self._request_cancel(db, run["id"], actor, reason)
        self._refresh_run()
        return self.snapshot()

    def _request_cancel(self, db, run_id, actor, reason):
        """
        记录批次取消意图并取消尚未开始的步骤。
        Args:
            db (Database): 当前事务使用的数据库连接。
            run_id (str): 目标批次的运行标识。
            actor (str): 执行本次操作的人员姓名。
            reason (str): 操作人填写的处理原因。
        Returns:
            None: 无返回值。
        """
        if self.store.meta("control_intent") != "cancel":
            self.store.set_meta("control_intent", "cancel")
            db.execute(
                "UPDATE steps SET state='cancelled' WHERE scope_id=@scope_id AND state='pending'"
            )
            self.store.event(
                self.now, "cancel_requested", run_id, {"actor": actor, "reason": reason}
            )

    def terminate(self, *, actor, expected_version=None):
        """
        立即结束当前模拟并保留最后记录的样品板位置。
        Args:
            actor (str): 执行本次操作的人员姓名。
            expected_version (int 或 None): 操作人所见的控制版本，省略时跳过版本比对，默认为 None。
        Returns:
            dict: 处理后的批次状态快照。
        """
        with self.store.transaction() as db:
            run = self._guard(actor, expected_version)
            if run["state"] not in TERMINAL_RUN_STATES:
                self.store.set_meta("control_intent", "cancel")
                self.store.set_meta("scheduling_blocked", False)
                db.execute("UPDATE runs SET state='cancelled' WHERE scope_id=@scope_id")
                db.execute(
                    "UPDATE steps SET state='cancelled' WHERE scope_id=@scope_id AND state IN ('pending','dispatching','running','reconciling','blocked')"
                )
                db.execute(
                    "UPDATE commands SET state='cancelled',ended=%s,result=%s WHERE scope_id=@scope_id AND state IN ('dispatching','running','reconciling','blocked')",
                    (self.now, encode({"outcome": "terminated"})),
                )
                db.execute("DELETE FROM locks WHERE scope_id=@scope_id")
                db.execute(
                    "UPDATE alarms SET state='resolved' WHERE scope_id=@scope_id AND state!='resolved'"
                )
                db.execute(
                    "UPDATE recovery_cases SET state='resolved',decision='terminated',actor=%s WHERE scope_id=@scope_id AND state='open'",
                    (actor,),
                )
                self.store.event(
                    self.now, "run_terminated", run["id"], {"actor": actor}
                )
        return self.snapshot()

    def _abandon_dependents(self, db, step_id):
        """
        沿依赖关系递归查找并放弃受影响的后续步骤。
        Args:
            db (Database): 当前事务使用的数据库连接。
            step_id (str): 当前步骤标识。
        Returns:
            None: 无返回值。
        """
        dependencies_by_step = {
            step["id"]: step["depends_on"] for step in self.workflow()["steps"]
        }
        abandoned = {step_id}
        while True:
            dependents = {
                item
                for item, dependencies in dependencies_by_step.items()
                if abandoned.intersection(dependencies)
            } - abandoned
            if not dependents:
                break
            abandoned.update(dependents)
        db.executemany(
            "UPDATE steps SET state='abandoned' WHERE scope_id=@scope_id AND id=%s AND state='pending'",
            [(item,) for item in sorted(abandoned - {step_id})],
        )

    def acknowledge_alarm(self, command_id, *, actor, expected_version=None):
        """
        确认操作人已知悉报警，保留故障状态和资源锁。
        Args:
            command_id (str): 用于跟踪同一次执行的命令标识。
            actor (str): 执行本次操作的人员姓名。
            expected_version (int 或 None): 操作人所见的控制版本，省略时跳过版本比对，默认为 None。
        Returns:
            dict: 处理后的批次状态快照。
        """
        with self.store.transaction() as db:
            self._guard(actor, expected_version)
            alarm = db.execute(
                "SELECT * FROM alarms WHERE scope_id=@scope_id AND command_id=%s",
                (command_id,),
            ).fetchone()
            if not alarm:
                raise ValueError("Alarm not found")
            if alarm["state"] == "resolved":
                raise ConflictError("Alarm is already resolved")
            db.execute(
                "UPDATE alarms SET state='acknowledged' WHERE scope_id=@scope_id AND command_id=%s",
                (command_id,),
            )
            self.store.event(
                self.now, "alarm_acknowledged", command_id, {"actor": actor}
            )
        return self.snapshot()

    def _open_recovery(self, db, command_id):
        """
        查找仍处于阻塞状态且有待处理恢复记录的命令。
        Args:
            db (Database): 当前事务使用的数据库连接。
            command_id (str): 用于跟踪同一次执行的命令标识。
        Returns:
            tuple: 命令记录和解码后的步骤定义。
        """
        command = db.execute(
            """SELECT c.*,s.body FROM commands c JOIN steps s ON c.scope_id=s.scope_id AND c.step_id=s.id
                 JOIN recovery_cases r ON r.scope_id=c.scope_id AND r.command_id=c.id
                 WHERE c.scope_id=@scope_id AND c.id=%s AND c.state='blocked' AND r.state='open'""",
            (command_id,),
        ).fetchone()
        if command is None:
            raise ConflictError("This recovery case is no longer open")
        return command, json.loads(command["body"])

    def handle_fault(
        self, command_id, decision, *, actor, reason="", expected_version=None
    ):
        """
        按操作人选择处理模拟步骤故障，更新位置和调度状态。
        Args:
            command_id (str): 用于跟踪同一次执行的命令标识。
            decision (str): 处理方式，可选 retry、continue、skip 或 abandon。
            actor (str): 执行本次操作的人员姓名。
            reason (str): 处理原因，重试和继续时必填，最多 2000 字，默认为 ''。
            expected_version (int 或 None): 操作人所见的控制版本，省略时跳过版本比对，默认为 None。
        Returns:
            dict: 处理后的批次状态快照。
        """
        next_states = {
            "retry": "pending",
            "continue": "continued",
            "skip": "skipped",
            "abandon": "abandoned",
        }
        if decision not in next_states:
            raise ValueError("Unsupported fault action")
        if not isinstance(reason, str) or len(reason) > 2000:
            raise ValueError("处理原因最多 2000 字")
        reason = reason.strip()
        if decision in ("retry", "continue") and not reason:
            raise ValueError("请填写处理原因")
        with self.store.transaction() as db:
            run = self._guard(actor, expected_version)
            if (
                run["state"] in TERMINAL_RUN_STATES
                or self.store.meta("control_intent") == "cancel"
            ):
                raise ConflictError("The batch is already ending")
            _, step = self._open_recovery(db, command_id)
            if decision == "abandon":
                self._abandon_dependents(db, step["id"])

            # Simulation can advance a skipped or accepted transfer to its planned
            # destination. A retry or abandon uses the last reserved source.
            if step["kind"] == "transport":
                location = (
                    step["target"]
                    if decision in ("continue", "skip")
                    else step["source"]
                )
                if not self._position_has_capacity(db, location, step["plate_id"]):
                    raise ConflictError("模拟板位已被占用")
                self.store.move_plate(step["plate_id"], location)
            else:
                location = step["location"]

            result = {"outcome": decision, "simulated_location": location}
            self._close_command(
                db, command_id, step["id"], "cancelled", next_states[decision], result
            )
            self._record_recovery(db, command_id, decision, actor, reason, result)
            self.store.set_meta("control_intent", "run")
            self.store.set_meta("scheduling_blocked", False)
        self._refresh_run()
        return self.snapshot()

    def _close_command(
        self, db, command_id, step_id, command_state, step_state, result
    ):
        """
        更新命令及步骤的最终状态并释放该命令的资源锁。
        Args:
            db (Database): 当前事务使用的数据库连接。
            command_id (str): 用于跟踪同一次执行的命令标识。
            step_id (str): 当前步骤标识。
            command_state (str): 命令处理后的状态。
            step_state (str): 对应步骤的后续状态。
            result (dict): 需要写入命令记录的处理结果。
        Returns:
            None: 无返回值。
        """
        db.execute(
            "UPDATE commands SET state=%s,ended=%s,result=%s WHERE scope_id=@scope_id AND id=%s",
            (command_state, self.now, encode(result), command_id),
        )
        db.execute(
            "UPDATE steps SET state=%s WHERE scope_id=@scope_id AND id=%s",
            (step_state, step_id),
        )
        db.execute(
            "DELETE FROM locks WHERE scope_id=@scope_id AND command_id=%s",
            (command_id,),
        )
        db.execute(
            "UPDATE alarms SET state='resolved' WHERE scope_id=@scope_id AND command_id=%s",
            (command_id,),
        )

    def _record_recovery(self, db, command_id, decision, actor, reason, evidence):
        """
        保存恢复决定及其依据并写入审计事件。
        Args:
            db (Database): 当前事务使用的数据库连接。
            command_id (str): 用于跟踪同一次执行的命令标识。
            decision (str): 操作人选择的恢复方式。
            actor (str): 执行本次操作的人员姓名。
            reason (str): 操作人填写的处理原因。
            evidence (dict): 支持本次处理决定的观察记录或模拟结果。
        Returns:
            None: 无返回值。
        """
        db.execute(
            "UPDATE recovery_cases SET state='resolved',decision=%s,actor=%s,reason=%s,evidence=%s WHERE scope_id=@scope_id AND command_id=%s",
            (decision, actor, reason, encode(evidence), command_id),
        )
        self.store.event(
            self.now,
            "recovery_resolved",
            command_id,
            {
                "actor": actor,
                "decision": decision,
                "reason": reason,
                "evidence": evidence,
            },
        )

    def resolve(
        self, command_id, decision, *, actor, reason, evidence, expected_version=None
    ):
        """
        在同一事务内根据人工核实记录处理阻塞命令，观察结果由操作人提供。
        Args:
            command_id (str): 用于跟踪同一次执行的命令标识。
            decision (str): 恢复决定，可选 completed、not_started、retry、abandon 或 end。
            actor (str): 执行本次操作的人员姓名。
            reason (str): 操作人填写的处理原因。
            evidence (dict): 设备已停止的确认、样品板标识、实测位置、观察记录及所需动作结果。
            expected_version (int 或 None): 操作人所见的控制版本，省略时跳过版本比对，默认为 None。
        Returns:
            dict: 处理后的批次状态快照。
        """
        if decision not in ("completed", "not_started", "retry", "abandon", "end"):
            raise ValueError("Unsupported recovery decision")
        if not isinstance(reason, str) or not reason.strip() or len(reason) > 2000:
            raise ValueError("Recovery reason is required")
        if not isinstance(evidence, dict) or evidence.get("device_stopped") is not True:
            raise ValueError("Evidence must confirm the device has stopped")
        observation = evidence.get("observation")
        if (
            not isinstance(observation, str)
            or not observation.strip()
            or len(observation) > 4000
        ):
            raise ValueError("An observation record is required")
        with self.store.transaction() as db:
            run = self._guard(actor, expected_version)
            cancelling = self.store.meta("control_intent") == "cancel"
            if cancelling and decision in ("retry", "abandon"):
                raise ConflictError("The batch is already ending")
            command, step = self._open_recovery(db, command_id)
            observed_location = evidence.get("location")
            if step["kind"] != "transport":
                valid_locations = (step["location"],)
            elif decision in ("abandon", "end"):
                valid_locations = (
                    step["source"],
                    step["target"],
                    step["device_id"] + ".slot1",
                )
            else:
                valid_locations = (
                    step["target"] if decision == "completed" else step["source"],
                )
            if (
                evidence.get("plate_id") != step["plate_id"]
                or observed_location not in valid_locations
                or observed_location not in self.scheduler.locations
            ):
                raise ValueError(
                    "Plate identity or observed location does not match this decision"
                )
            if not self._position_has_capacity(db, observed_location, step["plate_id"]):
                raise ConflictError(
                    "The observed location is occupied by another plate"
                )
            if decision == "completed":
                result = evidence.get("result", {})
                if not isinstance(result, dict):
                    raise ValueError("Result must be an object")
                result = dict(
                    result,
                    plate_id=step["plate_id"],
                    step_id=step["id"],
                    manual_observation=True,
                )
                if step["kind"] == "transport":
                    result["confirmed_location"] = observed_location
                if (
                    step["capability"] == "identity.scan"
                    and evidence.get("barcode")
                    != step["parameters"]["expected_barcode"]
                ):
                    raise ValueError("Observed barcode is required and must match")
                if step["capability"] == "identity.scan":
                    result["barcode"] = evidence["barcode"]
                if step["capability"] == "fluorescence.measure":
                    import math

                    if (
                        type(result.get("value")) not in (int, float)
                        or not math.isfinite(result["value"])
                        or not isinstance(result.get("unit"), str)
                        or not result["unit"].strip()
                        or result.get("method_id") != step["parameters"]["method_id"]
                    ):
                        raise ValueError(
                            "Measurement value, unit and matching method_id are required"
                        )
                self._apply_completion(
                    command, step, {"ended": self.now, "result": result}
                )
            else:
                command_state = "not_started"
                next_state = "cancelled" if cancelling else "pending"
                if decision == "end":
                    self._request_cancel(db, run["id"], actor, reason)
                    command_state = next_state = "cancelled"
                elif decision == "abandon":
                    self._abandon_dependents(db, step["id"])
                    command_state, next_state = "cancelled", "abandoned"
                outcome = "not_started" if decision == "retry" else decision
                self.store.move_plate(step["plate_id"], observed_location)
                self._close_command(
                    db,
                    command_id,
                    step["id"],
                    command_state,
                    next_state,
                    {"manual_observation": True, "outcome": outcome},
                )
            self._record_recovery(db, command_id, decision, actor, reason, evidence)
            if self.store.meta("control_intent") != "cancel":
                intent = "run" if decision in ("retry", "abandon") else "pause"
                self.store.set_meta("control_intent", intent)
            self.store.set_meta("scheduling_blocked", False)
        self._refresh_run()
        return self.snapshot()
