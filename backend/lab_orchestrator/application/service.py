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
from ..execution.controls import ConflictError
from ..devices.drivers import DeviceRouter, default_registry
from ..execution.engine import Engine
from ..persistence.storage import Store, digest, read_alarm_records
from ..workflows.validation import (
    plate_capacity,
    require_available_route,
    validate,
    validate_workcell,
)
from ..workflows.recipes import (
    compile_recipe,
    default_recipe,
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
    write_configuration,
)

SCENARIOS = {
    "normal": {},
    "lost_ack": {"plate_01.pipette": "lost_ack"},
    "unknown": {"plate_01.move_to_scan": "unknown"},
}


class BatchNotFoundError(ValueError):
    """A queued control targets a batch other than the active one."""


class PanelService:
    def __init__(self, directory, auto_interval=0.3, *, workcell_path=None):
        if auto_interval is not None and (
            type(auto_interval) not in (int, float) or not 0.05 <= auto_interval <= 60
        ):
            raise ValueError("auto_interval must be between 0.05 and 60 seconds")
        self.directory = Path(directory).resolve()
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
            self.ready.result(timeout=20)
        except BaseException:
            self._closed = True
            raise

    def call(self, action, **payload):
        if self._closed:
            raise RuntimeError("Control service is closed")
        future = Future()
        self.queue.put((action, payload, future))
        # Accepted operations finish exactly once; HTTP disconnects do not cancel them.
        return future.result(timeout=30)

    def _worker(self):
        self.engine = None
        self.router = None
        self.panel = None
        self.current = None
        try:
            self.flow = json.loads(
                (EXAMPLES_DIR / "workflow.json").read_text(encoding="utf-8")
            )
            self.example_cell = json.loads(
                (EXAMPLES_DIR / "workcell.json").read_text(encoding="utf-8")
            )
            self.registry = default_registry()
            self.panel = Store(self.directory / "panel.sqlite")
            self.device_controls = self.panel.meta("device_controls", {})
            self._apply_configuration(self._read_configuration())
            self.current = self.panel.meta("current")
            if self.current:
                self._open(self.current)
                self.engine.recover()
                state = self.engine.snapshot()
                if (
                    state["state"] not in ("succeeded", "cancelled")
                    and state["control_intent"] != "cancel"
                ):
                    self.engine.pause(actor="system:service-restart")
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
                            if state in ("running", "pausing", "cancelling"):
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
        path = self.directory / "batches" / record["session_id"]
        with_config = Store(path / "runtime.sqlite")
        try:
            batch_cell = with_config.meta("workcell", self.cell)
            run = with_config.db.execute("SELECT state FROM runs").fetchone()
            if (
                run
                and run["state"] not in ("succeeded", "cancelled")
                and batch_cell != self.cell
            ):
                raise ValueError("当前批次尚未结束，请恢复该批次原有的工作站配置")
        finally:
            with_config.close()
        router = DeviceRouter(
            batch_cell,
            path / "devices",
            self.registry,
            faults=record.get("faults", SCENARIOS[record["scenario"]]),
        )
        try:
            engine = Engine(batch_cell, path / "runtime.sqlite", router)
        except BaseException:
            router.close()
            raise
        self.router = router
        self.engine = engine

    def _save_summary(self):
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
            self.panel.set_meta("summary:" + self.current["session_id"], summary)

    def _state(self):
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

    def _read_configuration(self):
        path = (
            self.workcell_path if self.workcell_path.exists() else self.workcell_source
        )
        return json.loads(path.read_text(encoding="utf-8-sig"))

    def _apply_configuration(self, configuration):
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
        builtin = default_recipe(self.cell, self.flow)
        # Template visibility depends on the topology, while preview checks live availability.
        topology = {
            **self.cell,
            "devices": [{**device, "state": "idle"} for device in self.cell["devices"]],
        }
        try:
            compile_recipe(topology, builtin)
        except ValueError:
            self.builtin_recipe = None
        else:
            self.builtin_recipe = builtin

    def _starter_recipe(self):
        if self.builtin_recipe:
            return self.builtin_recipe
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
        device = next((row for row in self.cell["devices"] if row["id"] == device_id), None)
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
            device, transport, submission["capability"], submission["parameter_value"],
            submission["input_data"],
        )

    def _change_device(
        self, action, actor, expected_revision, device_id=None, device=None
    ):
        if not isinstance(actor, str) or not actor.strip() or len(actor) > 100:
            raise ValueError("请填写操作人")
        if (
            expected_revision != self.workcell_revision
            or digest(self._read_configuration()) != self.workcell_revision
        ):
            raise ConflictError(
                "工作站配置已更新，请刷新后重试。若从外部修改文件，请重启后台。"
            )
        current = self.engine.snapshot() if self.engine else None
        if current and (
            current["state"] not in ("succeeded", "cancelled") or current["locks"]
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
        write_configuration(self.workcell_path, updated)
        self._apply_configuration(updated)
        return self._state()

    def _guard_device_references(self, updated, deleted_id, current):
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
        for record in self.panel.meta("recipes", []):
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
        self._device_states()
        self.engine.tick(self.engine.now + 1)

    def _recipes(self):
        saved = [
            record
            for record in self.panel.meta("recipes", [])
            if not record.get("deleted_at")
        ]
        return (
            [{"recipe": self.builtin_recipe, "builtin": True}, *saved]
            if self.builtin_recipe
            else saved
        )

    def _guard_recipe(self, recipe_id, actor, expected):
        if not isinstance(actor, str) or not actor.strip() or len(actor) > 100:
            raise ValueError("Operator name is required")
        if type(expected) is not int or expected < 0:
            raise ValueError("Template expected_version must be a non-negative integer")
        if not isinstance(recipe_id, str) or not recipe_id.strip():
            raise ValueError("流程标识必填")
        if recipe_id.startswith("builtin_"):
            raise ValueError("内置流程请另存为新模板")
        records = self.panel.meta("recipes", [])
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

    def _append_recipe(self, records, recipe, actor):
        record = {
            "recipe": recipe,
            "builtin": False,
            "actor": actor,
            "saved_at": datetime.now(timezone.utc).isoformat(),
        }
        with self.panel.transaction():
            self.panel.set_meta("recipes", [*records, record])
        return record

    def _save_recipe(self, payload):
        recipe = copy.deepcopy(payload.get("recipe"))
        if not isinstance(recipe, dict):
            raise ValueError("流程配置必填")
        actor = payload.get("actor")
        records, _, version = self._guard_recipe(
            recipe.get("id"), actor, payload.get("expected_version")
        )
        recipe["version"] = version
        preview_recipe(self.cell, recipe)
        return self._append_recipe(records, recipe, actor)

    def _rename_recipe(self, payload):
        actor = payload.get("actor")
        name = payload.get("name")
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 100:
            raise ValueError("请填写流程名称（最多 100 字）")
        records, latest, version = self._guard_recipe(
            payload.get("recipe_id"), actor, payload.get("expected_version")
        )
        if not latest:
            raise ConflictError("未找到已保存模板")
        recipe = {**latest["recipe"], "name": name.strip(), "version": version}
        return self._append_recipe(records, recipe, actor)

    def _delete_recipe(self, payload):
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
        for record in active:
            if record["recipe"]["version"] in deleted:
                record.update(deleted_at=stamp, deleted_by=actor)
        with self.panel.transaction():
            self.panel.set_meta("recipes", records)
        return {"recipe_id": recipe_id, "deleted_versions": sorted(deleted)}

    @staticmethod
    def _faults(scenario, workflow):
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
        catalog = self.panel.meta("catalog", [])
        prior = next((r for r in catalog if r["key"] == key), None)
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
            if old["state"] not in ("succeeded", "cancelled") or old["locks"]:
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
            engine = Engine(self.cell, path / "runtime.sqlite", router)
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
                self.panel.set_meta("catalog", catalog + [record])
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

    def _alarm_history(self):
        current_session = self.current["session_id"] if self.current else None
        alarms = []
        for record in self.panel.meta("catalog", []):
            session_id = record["session_id"]
            if session_id == current_session:
                continue
            path = self.directory / "batches" / session_id / "runtime.sqlite"
            if path.is_file():
                alarms.extend(read_alarm_records(path))
        return sorted(alarms, key=lambda alarm: alarm["occurred_at"] or "", reverse=True)

    def _dispatch(self, action, payload):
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
                "device_profiles": profile_options(self.example_cell),
                "workcell_revision": self.workcell_revision,
            }
        if action == "recipes":
            return self._recipes()
        if action == "save_recipe":
            return self._save_recipe(payload)
        if action == "rename_recipe":
            return self._rename_recipe(payload)
        if action == "delete_recipe":
            return self._delete_recipe(payload)
        if action == "preview_recipe":
            return preview_recipe(self._available_cell(), payload.get("recipe"))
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
        if action == "alarm_history":
            return self._alarm_history()
        if action == "history":
            self._save_summary()
            return [
                self.panel.meta("summary:" + r["session_id"], r)
                for r in reversed(self.panel.meta("catalog", []))
            ]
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
        elif action in ("pause", "resume", "cancel", "acknowledge_alarm", "resolve"):
            getattr(self.engine, action)(**payload)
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
        if self._closed:
            return
        if self.thread.is_alive():
            self.call("close")
            self.thread.join(20)
            if self.thread.is_alive():
                raise RuntimeError("Controller did not shut down")
        self._closed = True
