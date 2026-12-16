"""Build the operator console's read-only view of station and run state."""

from collections import defaultdict
from itertools import count
import re

DEVICE_NAMES = {
    "robot": "机械臂",
    "liquid_handler": "移液站",
    "sealer": "封膜机",
    "peeler": "撕膜机",
    "shaker": "振荡器",
    "fridge": "冰箱",
    "stack": "耗材堆栈",
    "fluorometer": "荧光检测仪",
    "centrifuge": "离心机",
    "scanner": "扫码器",
}


def numbered_devices(devices):
    """
    按设备类型分配显示编号，保留设备标识和原始运行配置。
    Args:
        devices (list): 工作站中的设备配置列表。
    Returns:
        list: 补充编号和显示名称的设备列表。
    """
    ordered = sorted(devices, key=lambda device: device["id"])
    assigned = {}
    used = defaultdict(set)
    for device in ordered:
        if "number" not in device:
            continue
        number = device["number"]
        kind = device["kind"]
        if type(number) is not int or number < 1:
            raise ValueError(f"设备 {device['id']} 的编号必须为正整数")
        if number in used[kind]:
            raise ValueError(f"同类设备编号重复：{kind}-{number}")
        assigned[device["id"]] = number
        used[kind].add(number)

    for device in ordered:
        key = device["id"]
        match = re.search(r"[_-]([1-9][0-9]*)$", key)
        if key not in assigned and match:
            number = int(match.group(1))
            if number not in used[device["kind"]]:
                assigned[key] = number
                used[device["kind"]].add(number)

    for device in ordered:
        key = device["id"]
        kind = device["kind"]
        if key not in assigned:
            number = next(value for value in count(1) if value not in used[kind])
            assigned[key] = number
            used[kind].add(number)

    return [
        {
            **device,
            "number": assigned[device["id"]],
            "display_name": f"{device.get('model_name') or DEVICE_NAMES.get(device['kind'], device['kind'])}-{assigned[device['id']]}",
        }
        for device in devices
    ]


def station_state(
    cell,
    default_workflow,
    engine,
    session,
    service_error,
    device_states,
    device_controls,
):
    """
    合并批次快照、设备状态和工作站信息供控制台展示。
    Args:
        cell (dict): 工作站的设备、板位、资源和转运配置。
        default_workflow (dict): 未启动批次时展示的默认工作流。
        engine (Engine 或 None): 当前批次执行引擎。
        session (dict 或 None): 当前批次的会话记录。
        service_error (str 或 None): 最近一次服务错误信息。
        device_states (dict): 按设备标识索引的运行状态。
        device_controls (dict): 按设备标识索引的上下线控制记录。
    Returns:
        dict: 包含板位、会话、设备和服务错误的工作站状态。
    """
    if engine:
        state = engine.snapshot()
        workflow = engine.workflow()
        schedule = engine.inspect_schedule(state, service_error=service_error)
    else:
        state = {
            "state": "empty",
            "run_id": None,
            "version": 0,
            "sim_time": 0,
            "steps": [],
            "commands": [],
            "events": [],
            "locks": [],
            "alarms": [],
            "recoveries": [],
            "positions": {},
            "certainty": {},
            "control_intent": "pause",
        }
        workflow = default_workflow
        schedule = []

    commands = {command["id"]: command for command in state["commands"]}
    locked = {lock["resource"]: commands[lock["command_id"]] for lock in state["locks"]}
    devices = []
    for device in cell["devices"]:
        device_id = device["id"]
        command = locked.get(device_id + ".processing")
        status = device_states[device_id]
        if command and status == "idle":
            status = "unknown" if command["state"] == "blocked" else "busy"
        devices.append(
            {
                **device,
                "status": status,
                "enabled": device_controls.get(device_id, {}).get("enabled", True),
                "current_step": command["step_id"] if command else None,
            }
        )

    return {
        **state,
        "devices": devices,
        "locations": cell["locations"],
        "session": session,
        "service_error": service_error,
        "mode": "simulation",
        "workflow": workflow,
        "schedule": schedule,
    }
