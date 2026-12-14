"""Build and persist device instances in the editable station topology."""

import json
import os
import re
from tempfile import NamedTemporaryFile
from uuid import uuid4

from ..workflows.validation import normalize_custom_actions, require
from .station import DEVICE_NAMES, numbered_devices


class DeviceNotFoundError(ValueError):
    pass


def device_slots(cell, device_id):
    reachable = set(cell["transport"]["reachable_locations"])
    return [
        {
            **slot,
            "point": slot.get("point", slot["id"]),
            "reachable": slot["id"] in reachable,
        }
        for slot in cell["locations"]
        if slot["device_id"] == device_id
    ]


def device_profiles(example):
    return {
        device["kind"]: device
        for device in example["devices"]
        if device["id"] != example["transport"]["robot_id"]
    }


def profile_options(example):
    profiles = [
        {
            "kind": kind,
            "name": DEVICE_NAMES.get(kind, kind),
            "slot_count": len(device_slots(example, device["id"])),
            "capabilities": device["capabilities"],
        }
        for kind, device in device_profiles(example).items()
    ]
    return [*profiles, {"kind": "custom", "name": "自定义模拟设备", "slot_count": 1, "capabilities": []}]


def device_resources(cell, device_id):
    return [
        resource
        for resource in cell["resources"]
        if resource["id"].startswith(device_id + ".")
    ]


def write_configuration(path, configuration):
    # Replace a fully written file in the same directory, including on Windows.
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, delete=False
    ) as stream:
        temporary = stream.name
        try:
            json.dump(
                configuration, stream, ensure_ascii=False, indent=2, allow_nan=False
            )
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
            stream.close()
            os.replace(temporary, path)
        finally:
            stream.close()
            if os.path.exists(temporary):
                os.unlink(temporary)


def _slot_changes(cell, device, records, old_slots):
    require(
        isinstance(records, list) and 1 <= len(records) <= 32, "请配置 1 至 32 个板位"
    )
    device_id = device["id"]
    old = {slot["id"]: slot for slot in old_slots}
    reserved = {slot["id"] for slot in cell["locations"]}
    slots, reachable, points, used_ids = [], [], set(), set()
    for record in records:
        require(
            isinstance(record, dict)
            and not record.keys() - {"id", "point", "reachable"},
            "板位格式无效",
        )
        slot_id = record.get("id")
        if slot_id is None:
            number = 1
            while f"{device_id}.slot{number}" in reserved:
                number += 1
            slot_id = f"{device_id}.slot{number}"
            reserved.add(slot_id)
            slot = {
                "id": slot_id,
                "device_id": device_id,
                "capacity": 1,
                "plate_types": device["plate_types"],
            }
        else:
            require(
                isinstance(slot_id, str) and slot_id in old and slot_id not in used_ids,
                "板位不存在或重复",
            )
            slot = {
                key: value for key, value in old[slot_id].items() if key != "reachable"
            }
        used_ids.add(slot_id)
        point = (
            record.get("point", "").strip()
            if isinstance(record.get("point", ""), str)
            else None
        )
        require(point is not None and len(point) <= 100, "转运点位最多 100 个字符")
        point = point or slot_id
        require(point not in points, "同一设备的转运点位不能重复")
        points.add(point)
        slots.append({**slot, "point": point})
        access = record.get("reachable", True)
        require(type(access) is bool, "可达状态必须为布尔值")
        if access:
            reachable.append(slot_id)
    return slots, reachable


def change_device(cell, example, action, device_id, values):
    devices = numbered_devices(cell["devices"])
    previous = next(
        (device for device in cell["devices"] if device["id"] == device_id), None
    )
    if action != "create" and previous is None:
        raise DeviceNotFoundError("未找到设备")
    if action == "delete":
        require(
            device_id != cell["transport"]["robot_id"], "当前工作站的转运机械臂不可删除"
        )
        old_slots = {slot["id"] for slot in device_slots(cell, device_id)}
        removed_resources = {
            resource["id"] for resource in device_resources(cell, device_id)
        }
        require(
            not removed_resources.intersection(cell["transport"]["shared_resources"]),
            "设备资源仍被转运配置引用",
        )
        return {
            **cell,
            "devices": [
                device for device in cell["devices"] if device["id"] != device_id
            ],
            "resources": [
                resource
                for resource in cell["resources"]
                if resource["id"] not in removed_resources
            ],
            "locations": [
                slot for slot in cell["locations"] if slot["id"] not in old_slots
            ],
            "transport": {
                **cell["transport"],
                "reachable_locations": [
                    slot
                    for slot in cell["transport"]["reachable_locations"]
                    if slot not in old_slots
                ],
            },
        }

    fields = {"number", "physical_location", "protocol", "state", "slots", "model_name", "custom_actions"}
    require(
        isinstance(values, dict)
        and not values.keys() - (fields | ({"kind"} if action == "create" else set())),
        "设备配置存在不支持的字段",
    )
    if action == "create":
        kind = values.get("kind")
        profiles = device_profiles(example)
        require(isinstance(kind, str) and (kind in profiles or kind == "custom"), "请选择设备型号")
        if kind == "custom":
            plate_types = sorted({plate_type for device in example["devices"] for plate_type in device["plate_types"]})
            profile = {"id": "custom", "kind": "custom", "capabilities": [], "plate_types": plate_types,
                       "state": "idle", "driver": "simulated"}
        else:
            profile = profiles[kind]
        prefix = re.sub(r"[_-]\d+$", "", profile["id"])
    else:
        kind = previous["kind"]

    current = next(
        (device["number"] for device in devices if device["id"] == device_id), None
    )
    numbers = {
        device["number"]
        for device in devices
        if device["kind"] == kind and device["id"] != device_id
    }
    number = values.get("number", current)
    if number is None and action == "create":
        ids = {device["id"] for device in devices}
        number = next(
            (
                value
                for value in range(1, 10000)
                if value not in numbers and f"{prefix}_{value}" not in ids
            ),
            None,
        )
    require(
        type(number) is int and 1 <= number <= 9999, "设备编号须为 1 至 9999 的整数"
    )
    require(number not in numbers, "同类设备编号已存在")

    if action == "create":
        device_id = f"{prefix}_{number}"
        require(
            not any(device["id"] == device_id for device in devices),
            "设备 ID 已存在，请更换编号",
        )
        previous = {**profile, "id": device_id, "instance_id": uuid4().hex}
    device = {**previous, "number": number}
    if kind == "custom" or "model_name" in values:
        model = values.get("model_name", device.get("model_name"))
        require(kind == "custom" and isinstance(model, str) and 0 < len(model.strip()) <= 100,
                "请填写自定义型号名称（最多 100 字）")
        device["model_name"] = model.strip()
    if "custom_actions" in values:
        require(device_id != cell["transport"]["robot_id"], "工作站机械臂的能力固定")
        actions = normalize_custom_actions(values["custom_actions"])
        previous_actions = {item["id"] for item in previous.get("custom_actions", [])}
        device["capabilities"] = [cap for cap in previous["capabilities"] if cap not in previous_actions]
        device["capabilities"].extend(item["id"] for item in actions)
        if actions:
            device["custom_actions"] = actions
        else:
            device.pop("custom_actions", None)
    if kind == "custom":
        require(device.get("custom_actions"), "请至少为自定义设备添加一项能力")
    for field in ("physical_location", "protocol"):
        if field in values:
            text = values[field]
            require(
                isinstance(text, str) and len(text.strip()) <= 100,
                "设备位置或协议最多 100 个字符",
            )
            device[field] = text.strip()
    if "state" in values:
        require(values["state"] in ("idle", "offline", "fault"), "设备状态无效")
        device["state"] = values["state"]

    result = {
        **cell,
        "devices": [
            device if item["id"] == device_id else item for item in cell["devices"]
        ],
    }
    if action == "create":
        result["devices"].append(device)
        result["resources"] = [
            *cell["resources"],
            *(
                {"id": device_id + suffix, "capacity": 1}
                for suffix in (".processing", ".port")
            ),
        ]
    if action == "create" or "slots" in values:
        require(
            device_id != cell["transport"]["robot_id"], "工作站机械臂的夹具板位固定"
        )
        old_slots = device_slots(cell, device_id)
        records = values.get("slots")
        if "slots" not in values:
            records = [{"reachable": True}] if kind == "custom" else [
                {"reachable": slot["reachable"]}
                for slot in device_slots(example, profile["id"])
            ]
        slots, reachable = _slot_changes(cell, device, records, old_slots)
        old_ids = {slot["id"] for slot in old_slots}
        result["locations"] = [
            *(slot for slot in cell["locations"] if slot["id"] not in old_ids),
            *slots,
        ]
        result["transport"] = {
            **cell["transport"],
            "reachable_locations": [
                *(
                    slot
                    for slot in cell["transport"]["reachable_locations"]
                    if slot not in old_ids
                ),
                *reachable,
            ],
        }
    return result
