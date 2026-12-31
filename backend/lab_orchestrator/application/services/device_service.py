"""Device configuration, availability and single-device debugging."""

from datetime import datetime, timezone
import json

from ...execution.controls import ConflictError
from ...persistence.storage import digest
from ...workflows.validation import validate_workcell
from ..device_configuration import (
    DeviceNotFoundError,
    change_device,
    device_resources,
    device_slots,
)
from ..device_debug import debug_options, run_device_demo
from ..station import Station, numbered_devices
from .identifiers import next_number


class DeviceService:
    def __init__(self, station: Station):
        """
        初始化当前工作站的设备管理服务。
        Args:
            station (Station): 控制线程持有的工作站及其当前批次。
        Returns:
            None: 无返回值。
        """
        self.station = station

    @staticmethod
    def list_devices(state, payload):
        """
        按关键字与运行状态筛选已发布的设备信息。
        Args:
            state (dict): 已发布的工作站状态快照。
            payload (dict): 可含关键字 q 和设备状态 state 的查询条件。
        Returns:
            list: 与查询条件匹配的设备记录。
        """
        q = payload.get("q", "").casefold()
        return [
            d
            for d in state["devices"]
            if q in json.dumps(d, ensure_ascii=False).casefold()
            and (not payload.get("state") or d["status"] == payload["state"])
        ]

    def drivers(self):
        """
        读取当前路由的驱动能力，尚未建立路由时列出已注册驱动。
        Args:
            无。
        Returns:
            list: 驱动能力描述或驱动键列表。
        """
        return (
            self.station.router.describe()
            if self.station.router
            else [{"driver": k} for k in self.station.registry.keys()]
        )

    @staticmethod
    def device(state, configuration, device_id):
        """
        查询单台设备的配置和可编辑范围。
        Args:
            state (dict): 已发布的工作站状态快照。
            configuration (dict): 与状态快照对应的工作站配置。
            device_id (str): 目标设备的唯一标识。
        Returns:
            dict: 设备、板位、资源、固定标志及配置版本。
        """
        device = next((row for row in state["devices"] if row["id"] == device_id), None)
        if device is None:
            raise DeviceNotFoundError("未找到设备")
        fixed = device_id == configuration["transport"]["robot_id"]
        return {
            "device": device,
            "slots": device_slots(configuration, device_id),
            "resources": device_resources(configuration, device_id),
            "fixed": fixed,
            "workcell_revision": state["workcell_revision"],
        }

    @staticmethod
    def debug_device(cell, revision, device_id, submission=None, *, panel=None):
        """
        查询单机调试选项，或核对配置版本后执行一次模拟。
        Args:
            cell (dict): 工作站的设备、板位、资源和转运配置。
            revision (str): 用于判断调试请求是否过期的工作站配置版本。
            device_id (str): 目标设备的唯一标识。
            submission (dict 或 None): 含配置版本、动作及输入的请求，为空时仅查询选项，默认为 None。
            panel (Repository 或 None): 仅调试提交时由工作站控制线程提供。
        Returns:
            dict: 可用动作和配置版本，或本次模拟的输入输出记录。
        """
        device = next((row for row in cell["devices"] if row["id"] == device_id), None)
        if device is None:
            raise DeviceNotFoundError("未找到设备")
        transport = cell["transport"]
        if submission is None:
            return {
                "workcell_revision": revision,
                "demos": debug_options(device, transport),
            }
        if submission["expected_revision"] != revision:
            raise ConflictError("设备配置已更新，请重新加载调试动作。")
        with panel.transaction():
            number = panel.meta("last_debug_number", 0) + 1
            panel.set_meta("last_debug_number", number)
        return run_device_demo(
            device,
            transport,
            submission["capability"],
            submission["parameter_value"],
            submission["input_data"],
            command_id=f"debug_{number:06d}",
        )

    def change_device(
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
            expected_revision != self.station.workcell_revision
            or digest(self.station.panel.configuration())
            != self.station.workcell_revision
        ):
            raise ConflictError("工作站配置已更新，请刷新后重试。")
        if not self.station.group.finished():
            raise ConflictError("请先结束当前批次并确认资源释放，再修改设备配置")
        instance_id = None
        if action == "create":
            ids = {
                row.get("instance_id", "")
                for row in self.station.configuration["devices"]
            }
            last = self.station.panel.meta("last_instance_number", 0)
            number = next_number("instance_", ids, last)
            instance_id = f"instance_{number:06d}"
        updated = change_device(
            self.station.configuration,
            self.station.profiles,
            action,
            device_id,
            device,
            instance_id=instance_id,
        )
        validate_workcell(updated)
        numbered_devices(updated["devices"])
        self._guard_device_references(
            updated, device_id if action == "delete" else None
        )
        with self.station.panel.transaction():
            if instance_id is not None:
                self.station.panel.set_meta("last_instance_number", number)
            self.station.panel.save_configuration(updated)
        self.station.apply_configuration(updated)
        return self.station.state()

    def _guard_device_references(self, updated, deleted_id):
        """
        检查设备或板位变更是否影响在位样品板和已有引用。
        Args:
            updated (dict): 拟保存的工作站配置。
            deleted_id (str 或 None): 被删除的设备标识，未删除设备时为空。
        Returns:
            None: 无返回值。
        """
        removed = {slot["id"] for slot in self.station.configuration["locations"]} - {
            slot["id"] for slot in updated["locations"]
        }
        if removed and any(
            b.engine.has_plate_at(removed) for b in self.station.group.members.values()
        ):
            raise ConflictError("板位仍有样品板，请先完成转移")
        removed.update(
            set(self.station.configuration["transport"]["reachable_locations"])
            - set(updated["transport"]["reachable_locations"])
        )
        if not removed and deleted_id is None:
            return
        for record in self.station.panel.recipes() + self.station.panel.recipes(
            simulation=True
        ):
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

    def set_device_enabled(self, device_id, enabled, actor):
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
        states = self.station.device_states()
        if device_id not in states:
            raise ValueError("未找到设备")
        current = self.station.active_device_controls.get(device_id, {}).get(
            "enabled", True
        )
        if enabled and states[device_id] not in ("idle", "disabled"):
            raise ConflictError("设备离线或故障，恢复后才能上线")
        if enabled == current:
            return self.station.state()
        if not enabled and self.station.engine:
            if any(
                b.engine.is_resource_locked(device_id + ".processing")
                for b in self.station.group.members.values()
            ):
                raise ConflictError(
                    "设备资源仍被占用，请等待当前动作完成或核实后再下线"
                )
        instance = next(
            d for d in self.station.configuration["devices"] if d["id"] == device_id
        )
        controls = {
            **self.station.device_controls,
            device_id: {
                "enabled": enabled,
                "actor": actor.strip(),
                "instance_id": instance.get("instance_id"),
                "changed_at": datetime.now(timezone.utc).isoformat(),
            },
        }
        with self.station.panel.transaction():
            self.station.panel.set_meta("device_controls", controls)
        self.station.device_controls = controls
        self.station.active_device_controls[device_id] = controls[device_id]
        return self.station.state()
