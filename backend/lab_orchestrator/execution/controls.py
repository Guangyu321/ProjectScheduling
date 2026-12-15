"""Durable operator controls; mutations share the engine's transaction boundary."""

import json
from ..persistence.storage import encode


TERMINAL_RUN_STATES = ("succeeded", "partial", "cancelled")


class ConflictError(ValueError):
    """The submitted state version or transition is no longer applicable."""


class Controls:
    def _guard(self, actor, expected_version=None):
        if not isinstance(actor, str) or not actor.strip() or len(actor) > 100:
            raise ValueError("Operator name is required (maximum 100 characters)")
        if expected_version is not None:
            if type(expected_version) is not int or expected_version != self._version():
                raise ConflictError(
                    "State changed; refresh before submitting this action"
                )
        run = self.store.db.execute("SELECT * FROM runs WHERE scope_id=@scope_id").fetchone()
        if not run:
            raise ConflictError("No batch has been submitted")
        return run

    def _version(self):
        # Operator decisions and recovery changes invalidate forms; routine
        # command progress must not make pause/cancel race every scheduler tick.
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
        """Stop new dispatch and let in-flight actions reach a verified state."""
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
        """Resume only after all uncertain commands have been reconciled."""
        with self.store.transaction() as db:
            run = self._guard(actor, expected_version)
            if (
                run["state"] not in ("paused", "pausing")
                or self.store.meta("control_intent") == "cancel"
            ):
                raise ConflictError("Only a paused or pausing batch may resume")
            if db.execute("SELECT 1 FROM recovery_cases WHERE scope_id=@scope_id AND state='open'").fetchone():
                raise ConflictError("Resolve open recovery cases first")
            if db.execute("SELECT 1 FROM steps WHERE scope_id=@scope_id AND state='blocked'").fetchone():
                raise ConflictError("Uncertain actions still hold resources")
            self.store.set_meta("control_intent", "run")
            self.store.set_meta("scheduling_blocked", False)
            self.store.event(self.now, "resume_requested", run["id"], {"actor": actor})
        self._refresh_run()
        return self.snapshot()

    def cancel(self, *, actor, reason, expected_version=None):
        """Cancel unstarted work; never pretend an uncertain physical action stopped."""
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
        if self.store.meta("control_intent") != "cancel":
            self.store.set_meta("control_intent", "cancel")
            db.execute("UPDATE steps SET state='cancelled' WHERE scope_id=@scope_id AND state='pending'")
            self.store.event(
                self.now, "cancel_requested", run_id, {"actor": actor, "reason": reason}
            )

    def terminate(self, *, actor, expected_version=None):
        """End this simulation immediately, preserving the last recorded plate positions."""
        with self.store.transaction() as db:
            run = self._guard(actor, expected_version)
            if run["state"] not in TERMINAL_RUN_STATES:
                self.store.set_meta("control_intent", "cancel")
                self.store.set_meta("scheduling_blocked", False)
                db.execute("UPDATE runs SET state='cancelled' WHERE scope_id=@scope_id")
                db.execute("UPDATE steps SET state='cancelled' WHERE scope_id=@scope_id AND state IN ('pending','dispatching','running','reconciling','blocked')")
                db.execute(
                    "UPDATE commands SET state='cancelled',ended=%s,result=%s WHERE scope_id=@scope_id AND state IN ('dispatching','running','reconciling','blocked')",
                    (self.now, encode({"outcome": "terminated"})),
                )
                db.execute("DELETE FROM locks WHERE scope_id=@scope_id")
                db.execute("UPDATE alarms SET state='resolved' WHERE scope_id=@scope_id AND state!='resolved'")
                db.execute(
                    "UPDATE recovery_cases SET state='resolved',decision='terminated',actor=%s WHERE scope_id=@scope_id AND state='open'",
                    (actor,),
                )
                self.store.event(self.now, "run_terminated", run["id"], {"actor": actor})
        return self.snapshot()

    def _abandon_dependents(self, db, step_id):
        dependencies_by_step = {
            step["id"]: step["depends_on"]
            for step in self.workflow()["steps"]
        }
        abandoned = {step_id}
        while True:
            dependents = {
                item for item, dependencies in dependencies_by_step.items()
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
        """Acknowledge awareness without clearing the root cause or resource locks."""
        with self.store.transaction() as db:
            self._guard(actor, expected_version)
            alarm = db.execute(
                "SELECT * FROM alarms WHERE scope_id=@scope_id AND command_id=%s", (command_id,)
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
        command = db.execute(
            """SELECT c.*,s.body FROM commands c JOIN steps s ON c.scope_id=s.scope_id AND c.step_id=s.id
                 JOIN recovery_cases r ON r.scope_id=c.scope_id AND r.command_id=c.id
                 WHERE c.scope_id=@scope_id AND c.id=%s AND c.state='blocked' AND r.state='open'""",
            (command_id,),
        ).fetchone()
        if command is None:
            raise ConflictError("This recovery case is no longer open")
        return command, json.loads(command["body"])

    def handle_fault(self, command_id, decision, *, actor, reason="", expected_version=None):
        """Apply an operator choice to a failed step in the virtual workflow."""
        next_states = {"retry": "pending", "continue": "continued", "skip": "skipped", "abandon": "abandoned"}
        if decision not in next_states:
            raise ValueError("Unsupported fault action")
        if not isinstance(reason, str) or len(reason) > 2000:
            raise ValueError("处理原因最多 2000 字")
        reason = reason.strip()
        if decision in ("retry", "continue") and not reason:
            raise ValueError("请填写处理原因")
        with self.store.transaction() as db:
            run = self._guard(actor, expected_version)
            if run["state"] in TERMINAL_RUN_STATES or self.store.meta("control_intent") == "cancel":
                raise ConflictError("The batch is already ending")
            _, step = self._open_recovery(db, command_id)
            if decision == "abandon":
                self._abandon_dependents(db, step["id"])

            # Simulation can advance a skipped or accepted transfer to its planned
            # destination. A retry or abandon uses the last reserved source.
            if step["kind"] == "transport":
                location = step["target"] if decision in ("continue", "skip") else step["source"]
                if not self._position_has_capacity(db, location, step["plate_id"]):
                    raise ConflictError("模拟板位已被占用")
                self.store.move_plate(step["plate_id"], location)
            else:
                location = step["location"]

            result = {"outcome": decision, "simulated_location": location}
            self._close_command(db, command_id, step["id"], "cancelled", next_states[decision], result)
            self._record_recovery(db, command_id, decision, actor, reason, result)
            self.store.set_meta("control_intent", "run")
            self.store.set_meta("scheduling_blocked", False)
        self._refresh_run()
        return self.snapshot()

    def _close_command(self, db, command_id, step_id, command_state, step_state, result):
        db.execute(
            "UPDATE commands SET state=%s,ended=%s,result=%s WHERE scope_id=@scope_id AND id=%s",
            (command_state, self.now, encode(result), command_id),
        )
        db.execute("UPDATE steps SET state=%s WHERE scope_id=@scope_id AND id=%s", (step_state, step_id))
        db.execute("DELETE FROM locks WHERE scope_id=@scope_id AND command_id=%s", (command_id,))
        db.execute("UPDATE alarms SET state='resolved' WHERE scope_id=@scope_id AND command_id=%s", (command_id,))

    def _record_recovery(self, db, command_id, decision, actor, reason, evidence):
        db.execute(
            "UPDATE recovery_cases SET state='resolved',decision=%s,actor=%s,reason=%s,evidence=%s WHERE scope_id=@scope_id AND command_id=%s",
            (decision, actor, reason, encode(evidence), command_id),
        )
        self.store.event(
            self.now, "recovery_resolved", command_id,
            {"actor": actor, "decision": decision, "reason": reason, "evidence": evidence},
        )

    def resolve(
        self, command_id, decision, *, actor, reason, evidence, expected_version=None
    ):
        """Record an operator observation and atomically reconcile a blocked command.

        The operator must verify the device has stopped and identify the plate
        and its observed location. This is an audited assertion, not telemetry.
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
                valid_locations = (step["source"], step["target"], step["device_id"] + ".slot1")
            else:
                valid_locations = (step["target"] if decision == "completed" else step["source"],)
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
                    db, command_id, step["id"], command_state, next_state,
                    {"manual_observation": True, "outcome": outcome},
                )
            self._record_recovery(db, command_id, decision, actor, reason, evidence)
            if self.store.meta("control_intent") != "cancel":
                intent = "run" if decision in ("retry", "abandon") else "pause"
                self.store.set_meta("control_intent", intent)
            self.store.set_meta("scheduling_blocked", False)
        self._refresh_run()
        return self.snapshot()
