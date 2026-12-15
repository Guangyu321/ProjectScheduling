"""Durable submit/query adapter for the simulated device-author interface."""

import copy
import json
import math
from queue import Empty, Queue
from threading import Event

from .driver_base import CommonStatus, finite_time
from .registry import create_device
from ..simulator import Simulator
from ...persistence.storage import digest, encode


class DriverAdapter(Simulator):
    """Keep the legacy actions ledger; record dispatch intent before do_task.

    Only the owning thread accesses MySQL. Callbacks from any thread enqueue
    evidence; submit/query drain it. An intent without durable evidence after
    restart is unknown, never a reason to repeat a device action.
    """

    def __init__(self, config, path, device=None):
        self.config = copy.deepcopy(config)
        self.device = device if device is not None else create_device(self.config)
        self._closed_event = Event()
        self._completions = Queue()
        self._pending = set()
        self._now = 0.0
        self.db = None
        try:
            if self.device.device_name != self.config["id"]:
                raise ValueError("Driver instance does not match configured device")
            if self.device.simulation_only is not True:
                raise ValueError("This adapter supports simulation only")
            super().__init__(path, faults=self.config.get("faults"))
            if self.device.init_driver(self.device.device_name) is not True:
                raise RuntimeError("Device initialization failed")
            self._refresh_status()
        except BaseException:
            self.close()
            raise

    def _check_open(self, now):
        if self._closed_event.is_set():
            raise RuntimeError("Driver adapter is closed")
        if not finite_time(now):
            raise ValueError("Simulation time must be finite and non-negative")
        self._now = max(self._now, now)

    def _callback(self, command_id):
        def completed(evidence):
            if self._closed_event.is_set():
                return
            try:
                snapshot = copy.deepcopy(evidence)
            except Exception:
                snapshot = None
            self._completions.put((command_id, snapshot))

        return completed

    @staticmethod
    def _valid_evidence(command, evidence):
        if not isinstance(evidence, dict) or evidence.get("state") != "succeeded":
            return False
        ended = evidence.get("ended")
        if not finite_time(ended) or ended < command["started"]:
            return False
        step = json.loads(command["body"])
        result = evidence.get("result")
        if not isinstance(result, dict):
            return False
        if (
            result.get("step_id") != step["id"]
            or result.get("plate_id") != step["plate_id"]
        ):
            return False
        if (
            step["kind"] == "transport"
            and result.get("confirmed_location") != step["target"]
        ):
            return False
        if (
            step["capability"] == "identity.scan"
            and result.get("barcode") != step["parameters"]["expected_barcode"]
        ):
            return False
        if step["capability"] == "fluorescence.measure":
            value = result.get("value")
            if (
                type(value) not in (int, float)
                or not math.isfinite(value)
                or not isinstance(result.get("unit"), str)
                or not result["unit"].strip()
                or result.get("method_id") != step["parameters"]["method_id"]
            ):
                return False
        return True

    def _drain(self):
        while True:
            try:
                command_id, evidence = self._completions.get_nowait()
            except Empty:
                break
            command = self.db.execute(
                "SELECT * FROM driver_commands WHERE scope_id=@scope_id AND id=%s", (command_id,)
            ).fetchone()
            if (
                command is None
                or self.db.execute(
                    "SELECT 1 FROM actions WHERE scope_id=@scope_id AND id=%s", (command_id,)
                ).fetchone()
            ):
                continue
            # Validate with the actual persistence serializer before consuming
            # this completion. Format errors must become durable uncertainty,
            # not leave a dequeued callback looking like an active operation.
            serialized = None
            try:
                if self._valid_evidence(command, evidence):
                    serialized = encode(evidence["result"])
                    serialized.encode("utf-8")
            except (
                ValueError,
                TypeError,
                KeyError,
                OverflowError,
                RecursionError,
                UnicodeError,
            ):
                serialized = None
            with self.db:
                if serialized is not None:
                    self.db.execute(
                        "INSERT INTO actions VALUES(@scope_id,%s,%s,%s,%s,%s,%s,%s)",
                        (
                            command_id,
                            command["payload_hash"],
                            command["step_id"],
                            command["started"],
                            float(evidence["ended"]),
                            command["fault"],
                            serialized,
                        ),
                    )
                    self.db.execute(
                        "UPDATE driver_commands SET outcome='succeeded' WHERE scope_id=@scope_id AND id=%s",
                        (command_id,),
                    )
                else:
                    self.db.execute(
                        "UPDATE driver_commands SET outcome='unknown' WHERE scope_id=@scope_id AND id=%s",
                        (command_id,),
                    )
            self._pending.discard(command_id)

    def _refresh_status(self):
        unknown = (
            self.db.execute(
                "SELECT 1 FROM actions WHERE scope_id=@scope_id AND fault='unknown' LIMIT 1"
            ).fetchone()
            is not None
        )
        busy = (
            self.db.execute(
                "SELECT 1 FROM actions WHERE scope_id=@scope_id AND fault!='unknown' AND ended>%s LIMIT 1",
                (self._now,),
            ).fetchone()
            is not None
        )
        unfinished = self.db.execute("""SELECT c.id,c.outcome FROM driver_commands c
            LEFT JOIN actions a ON a.scope_id=c.scope_id AND a.id=c.id WHERE c.scope_id=@scope_id AND a.id IS NULL""").fetchall()
        for row in unfinished:
            if row["outcome"] == "unknown" or row["id"] not in self._pending:
                unknown = True
            else:
                busy = True
        self.device.update_status(
            self.device.device_name,
            (
                CommonStatus.unknown
                if unknown
                else CommonStatus.busy if busy else CommonStatus.idle
            ),
        )

    def submit(self, command_id, step, now):
        self._check_open(now)
        step = copy.deepcopy(step)
        payload_hash = digest(step)
        self._drain()
        prior = self.db.execute(
            """SELECT payload_hash FROM actions WHERE scope_id=@scope_id AND id=%s
            UNION ALL SELECT payload_hash FROM driver_commands WHERE scope_id=@scope_id AND id=%s""",
            (command_id, command_id),
        ).fetchall()
        if prior:
            if any(row["payload_hash"] != payload_hash for row in prior):
                raise ValueError("Command id payload conflict")
            return self.query(command_id, now)
        params = {
            "command_id": command_id,
            "device_name": self.device.device_name,
            "step": step,
            "now": now,
        }
        self.device.validate_task(params)
        previous = self.db.execute(
            """SELECT 1 FROM actions WHERE scope_id=@scope_id AND step_id=%s
            UNION ALL SELECT 1 FROM driver_commands WHERE scope_id=@scope_id AND step_id=%s LIMIT 1""",
            (step["id"], step["id"]),
        ).fetchone()
        fault = "" if previous else self.faults.get(step["id"], "")
        with self.db:
            self.db.execute(
                "INSERT INTO driver_commands VALUES(@scope_id,%s,%s,%s,%s,%s,%s,%s)",
                (
                    command_id,
                    payload_hash,
                    step["id"],
                    now,
                    encode(step),
                    fault,
                    "pending",
                ),
            )
        self._pending.add(command_id)
        try:
            self.device.do_task(params, self._callback(command_id))
        except Exception:
            self._pending.discard(command_id)
            with self.db:
                self.db.execute(
                    "UPDATE driver_commands SET outcome='unknown' WHERE scope_id=@scope_id AND id=%s",
                    (command_id,),
                )
            self._drain()
            self._refresh_status()
            raise
        self._drain()
        self._refresh_status()
        if fault:
            raise TimeoutError("Simulated acknowledgement loss")
        return {"state": "running"}

    def query(self, command_id, now):
        self._check_open(now)
        self._drain()
        if self.db.execute(
            "SELECT 1 FROM actions WHERE scope_id=@scope_id AND id=%s", (command_id,)
        ).fetchone():
            result = super().query(command_id, now)
        else:
            row = self.db.execute(
                "SELECT outcome,fault FROM driver_commands WHERE scope_id=@scope_id AND id=%s", (command_id,)
            ).fetchone()
            running = (
                row is not None
                and row["outcome"] == "pending"
                and row["fault"] != "unknown"
                and command_id in self._pending
            )
            result = {"state": "running" if running else "unknown"}
        self._refresh_status()
        return result

    def describe(self):
        return {
            **super().describe(),
            "name": type(self.device).__name__,
            "kind": self.config["kind"],
            "actions": sorted(self.device.actions),
            "supports_position_feedback": "plate.transport" in self.device.actions,
        }

    def health(self):
        if not self._closed_event.is_set():
            self._drain()
            self._refresh_status()
        return {
            "online": not self._closed_event.is_set(),
            "mode": "simulation",
            **self.device.sync_data(self.device.device_name),
        }

    def execution_count(self):
        if self._closed_event.is_set():
            raise RuntimeError("Driver adapter is closed")
        return self.db.execute(
            "SELECT COUNT(*) FROM (SELECT id FROM actions WHERE scope_id=@scope_id UNION SELECT id FROM driver_commands WHERE scope_id=@scope_id) AS all_commands"
        ).fetchone()[0]

    def close(self):
        if not self._closed_event.is_set():
            self._closed_event.set()
            try:
                self.device.close()
            finally:
                super().close()
