"""Uniform lifecycle and explicit action dispatch for simulated devices."""

import copy
from collections import deque
from enum import Enum
import json
import math
from ...persistence.storage import encode


class CommonStatus(str, Enum):
    uninitialized = "uninitialized"
    idle = "idle"
    busy = "busy"
    paused = "paused"
    error = "error"
    offline = "offline"
    unknown = "unknown"


def finite_time(value):
    try:
        return type(value) in (int, float) and math.isfinite(value) and value >= 0
    except OverflowError:
        return False


class DriverBase:
    """One instance per configured device. Subclasses implement named actions.

    This base implements simulation only: a callback describes a scheduled
    outcome. DriverAdapter exposes it only when virtual time reaches ended.
    Real hardware needs a different execution/clock integration.
    """

    actions = {}
    simulation_only = True

    def __init__(self, config, refresh_data_cb=None):
        self.config = copy.deepcopy(config)
        self.actions = dict(type(self).actions)
        for action in self.config.get("custom_actions", []):
            self.actions.setdefault(action["id"], "simulate_custom_action")
        self.device_name = self.config["id"]
        if not isinstance(self.device_name, str) or not self.device_name.strip():
            raise ValueError("Device id must be non-empty")
        self.device_names = (self.device_name,)
        self.refresh_data_cb = refresh_data_cb
        self.status = CommonStatus.uninitialized
        self._closed = False
        self._initialized = False
        self._notification_error = None
        self._simulation_data = deque(maxlen=100)

    def simulate_custom_action(self, params):
        step = params["step"]
        return {"operation": step["capability"], "data": {"completed": True,
                "method_id": step["parameters"]["method_id"]}}

    def _check_name(self, device_name):
        if device_name != self.device_name:
            raise ValueError("Device name does not match this driver instance")

    def init_driver(self, device_name):
        self._check_name(device_name)
        if self._closed:
            raise RuntimeError("Device is closed")
        self._initialized = True
        self.update_status(device_name, CommonStatus.idle)
        return True

    def update_status(self, device_name, status):
        self._check_name(device_name)
        status = CommonStatus(status)
        if self.status == status:
            return
        self.status = status
        if self.refresh_data_cb:
            try:
                self.refresh_data_cb(device_name, status)
            except Exception as exc:
                # UI observers cannot undo an accepted device action.
                self._notification_error = f"{type(exc).__name__}: {exc}"

    def update_status_hook(self, device_name):
        self._check_name(device_name)
        return self.status

    def validate_task(self, params):
        self._check_name(params.get("device_name"))
        if self._closed or not self._initialized:
            raise RuntimeError("Device is closed or not initialized")
        step = params.get("step")
        if not isinstance(step, dict) or step.get("device_id") != self.device_name:
            raise ValueError("Step must target this device")
        capability = step.get("capability")
        if (
            capability not in self.actions
            or capability not in self.config["capabilities"]
        ):
            raise ValueError(f"Unsupported device capability: {capability}")
        if not isinstance(step.get("parameters"), dict):
            raise ValueError("Step parameters must be a dictionary")
        self._data_snapshot(step["parameters"])
        for value in (params.get("command_id"), step.get("id"), step.get("plate_id")):
            if not isinstance(value, str) or not value.strip():
                raise ValueError("Command, step and plate identities are required")
        now = params.get("now")
        duration = step.get("estimated_duration_s")
        if (
            not finite_time(now)
            or not finite_time(duration)
            or not finite_time(now + duration)
        ):
            raise ValueError("Simulation times must be finite and non-negative")
        self._data_snapshot(params.get("input_data", step.get("input_data", {})))

    def do_task(self, params, complete_cb):
        params = copy.deepcopy(params)
        self.validate_task(params)
        if not callable(complete_cb):
            raise ValueError("Completion callback must be callable")
        params["input_data"] = self._data_snapshot(
            params.get("input_data", params["step"].get("input_data", {}))
        )
        params["step"]["parameters"] = self._data_snapshot(params["step"]["parameters"])
        input_snapshot = copy.deepcopy(params["input_data"])
        parameter_snapshot = copy.deepcopy(params["step"]["parameters"])
        self.update_status(self.device_name, CommonStatus.busy)
        step = params["step"]
        try:
            # Names come exclusively from subclass source, never from input.
            result = getattr(self, self.actions[step["capability"]])(params)
            if not isinstance(result, dict):
                raise ValueError("Device action must return a result dictionary")
            result = self._data_snapshot(result)
            trace = {
                "command_id": params["command_id"],
                "device_name": self.device_name,
                "capability": step["capability"],
                "input_data": input_snapshot,
                "parameters": parameter_snapshot,
                "output_data": copy.deepcopy(result.get("data", result)),
                "started": params["now"],
                "ended": params["now"] + step["estimated_duration_s"],
                "state": "scheduled",
            }
            result = {
                **result,
                "simulated": True,
                "step_id": step["id"],
                "plate_id": step["plate_id"],
            }
            result["simulation"] = trace
            result = self._data_snapshot(result)
            self._simulation_data.append(copy.deepcopy(result["simulation"]))
            complete_cb(
                {
                    "state": "succeeded",
                    "ended": params["now"] + step["estimated_duration_s"],
                    "result": result,
                }
            )
        except Exception:
            self.update_status(self.device_name, CommonStatus.error)
            raise

    @staticmethod
    def _data_snapshot(data):
        """Debug payloads must be JSON objects, suitable for persisted results."""
        if not isinstance(data, dict):
            raise ValueError("Simulation data must be a JSON object")
        try:
            serialized = encode(data)
            serialized.encode("utf-8")
            return json.loads(serialized)
        except (
            ValueError,
            TypeError,
            OverflowError,
            RecursionError,
            UnicodeError,
        ) as exc:
            raise ValueError("Simulation data must be finite, UTF-8 JSON") from exc

    def simulate_task(self, params):
        """Run this device's synchronous simulation and return scheduled evidence.

        Uses the same do_task/action/simulate_* chain as the scheduler. It does
        not write a command ledger or advance virtual time. Use DriverAdapter
        for durable execution; use this method for isolated data-flow debugging.
        """
        completions = []
        self.do_task(params, completions.append)
        if len(completions) != 1:
            raise RuntimeError("Direct simulation requires one synchronous completion")
        return copy.deepcopy(completions[0])

    def get_simulation_data(self, command_id=None):
        """Return detached recent debug traces (at most 100 per instance)."""
        if command_id is None:
            return copy.deepcopy(list(self._simulation_data))
        return next(
            (
                copy.deepcopy(row)
                for row in reversed(self._simulation_data)
                if row["command_id"] == command_id
            ),
            None,
        )

    def clear_simulation_data(self):
        """Clear only the in-memory debug traces, never execution ledgers."""
        self._simulation_data.clear()

    def pause_task(self, device_name) -> bool:
        self._check_name(device_name)
        return False

    def stop_task(self, device_name) -> bool:
        self._check_name(device_name)
        return False

    def continue_task(self, device_name) -> bool:
        self._check_name(device_name)
        return False

    def sync_data(self, device_name):
        self._check_name(device_name)
        return {
            "device_name": self.device_name,
            "status": self.status.value,
            "notification_error": self._notification_error,
            "simulation": (
                copy.deepcopy(self._simulation_data[-1])
                if self._simulation_data
                else None
            ),
        }

    def reset_alarm(self, device_name):
        self._check_name(device_name)
        return False

    def close(self):
        if not self._closed:
            self._closed = True
            self.update_status(self.device_name, CommonStatus.offline)
