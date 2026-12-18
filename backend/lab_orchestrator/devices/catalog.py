"""Validated presentation metadata and creation defaults for registered simulators."""

from functools import cache
import json
import re

from ..core import paths
from .driver.registry import DEVICE_TYPES


def _unique_keys(pairs):
    """
    将 JSON 键值对还原为对象，遇到重复键时拒绝加载设备目录。
    Args:
        pairs (Iterable[tuple]): 解码器按原始顺序提供的键值对。
    Returns:
        dict: 已检查字段唯一性的 JSON 对象。
    """
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"设备目录字段重复：{key}")
        result[key] = value
    return result


def _text(value, limit=100):
    """
    判断设备目录中的文本是否非空且未超过长度限制。
    Args:
        value (object): 待校验的字段值。
        limit (int): 字符数上限，默认为 100。
    Returns:
        bool: 输入是有效的非空白字符串时为 True。
    """
    return isinstance(value, str) and bool(value.strip()) and len(value) <= limit


def _check(valid, context):
    """
    校验设备目录规则并在失败时指出出错位置。
    Args:
        valid (bool): 当前配置是否符合约束。
        context (str): 设备类型、动作或字段所在位置。
    Returns:
        None: 无返回值。
    """
    if not valid:
        raise ValueError(f"设备目录配置无效：{context}")


class DeviceCatalog:
    """Build API projections without exposing driver classes or dispatch methods."""

    def __init__(self, data):
        """
        校对目录与注册设备类型，建立名称、模板和动作索引。
        Args:
            data (dict): 以设备类型为键的设备目录配置。
        Returns:
            None: 无返回值。
        """
        _check(isinstance(data, dict), "根节点必须是对象")
        mismatch = data.keys() ^ DEVICE_TYPES.keys()
        _check(not mismatch, f"与注册类型不一致 {sorted(mismatch)}")
        self.devices = []
        self.options = []
        self.names = {}
        self.templates = {}
        self.actions = {}
        for kind, profile in data.items():
            self._add(kind, profile)
        self.custom_appearance = {key: data["custom"][key] for key in ("icon", "tone")}
        # Custom devices accept all plate types offered by the standard templates.
        self.templates["custom"]["plate_types"] = sorted(
            {
                plate
                for template in self.templates.values()
                for plate in template.get("plate_types", [])
            }
        )

    def _add(self, kind, profile):
        """
        检查单个设备型号的配置并登记模板、显示信息和支持动作。
        Args:
            kind (str): 设备目录中的类型标识。
            profile (dict): 该类型的型号、外观和动作配置。
        Returns:
            None: 无返回值。
        """
        fields = ("model", "version", "name", "category", "icon", "tone")
        required = {*fields, "actions"}
        if kind != "robot":
            required.update(("prefix", "reachable_slots"))
            if kind != "custom":
                required.add("plate_types")
        _check(isinstance(profile, dict) and profile.keys() == required, f"{kind} 字段")
        for key in fields:
            _check(_text(profile[key]), f"{kind}.{key}")
        _check(len(profile["icon"]) <= 2, f"{kind}.icon")
        _check(re.fullmatch(r"[a-z][a-z0-9-]*", profile["tone"]), f"{kind}.tone")
        actions = profile["actions"]
        _check(
            isinstance(actions, dict)
            and actions.keys() == DEVICE_TYPES[kind].actions.keys(),
            f"{kind}.actions 与驱动能力不一致",
        )
        for cap, action in actions.items():
            self._add_action(kind, profile, cap, action)
        entry = {key: profile[key] for key in fields}
        entry.update(kind=kind, capabilities=list(actions), creatable=kind != "robot")
        self.names[kind] = profile["name"]
        self.devices.append(entry)
        if kind == "robot":
            return

        prefix, slots = profile["prefix"], profile["reachable_slots"]
        _check(
            _text(prefix) and re.fullmatch(r"[A-Za-z0-9_-]+", prefix), f"{kind}.prefix"
        )
        _check(
            isinstance(slots, list)
            and 1 <= len(slots) <= 32
            and all(type(flag) is bool for flag in slots),
            f"{kind}.reachable_slots",
        )
        template = dict(
            prefix=prefix, capabilities=list(actions), reachable_slots=slots
        )
        if kind != "custom":
            plates = profile["plate_types"]
            _check(
                isinstance(plates, list) and plates and all(map(_text, plates)),
                f"{kind}.plate_types",
            )
            template["plate_types"] = plates
        self.templates[kind] = template
        self.options.append(
            dict(
                kind=kind,
                name=entry["name"],
                capabilities=list(actions),
                slot_count=len(slots),
                reachable_slots=slots,
            )
        )

    def _add_action(self, kind, profile, cap, action):
        """
        校验动作参数、时长与显示属性，登记对应能力的动作元数据。
        Args:
            kind (str): 设备目录中的类型标识。
            profile (dict): 该类型的型号、外观和动作配置。
            cap (str): 设备能力标识。
            action (dict): 动作标签、方法、预计耗时和调试配置。
        Returns:
            None: 无返回值。
        """
        context = f"{kind}.actions.{cap}"
        fields = {
            "label",
            "method_id",
            "estimated_duration_s",
            "debug_label",
            "debug_method",
        }
        _check(isinstance(action, dict) and action.keys() - {"icon"} == fields, context)
        for key in ("label", "debug_label"):
            _check(_text(action[key]), f"{context}.{key}")
        method = action["method_id"]
        _check(
            method == "" if cap == "plate.transport" else _text(method, 200),
            f"{context}.method_id",
        )
        _check(
            action["debug_method"] == "" or _text(action["debug_method"], 160),
            f"{context}.debug_method",
        )
        duration = action["estimated_duration_s"]
        _check(
            type(duration) in (int, float) and 0 < duration <= 86400 - 10,
            f"{context}.estimated_duration_s",
        )
        icon = action.get("icon", profile["icon"])
        _check(_text(icon, 2), f"{context}.icon")
        metadata = dict(action, icon=icon, tone=profile["tone"])
        _check(
            self.actions.setdefault(cap, metadata) == metadata,
            f"{context} 与同名能力定义冲突",
        )


@cache
def catalog():
    """
    首次调用时从包内 JSON 加载设备目录，进程重启后重新读取。
    Args:
        无。
    Returns:
        DeviceCatalog: 校验并缓存的设备目录。
    """
    return DeviceCatalog(
        json.loads(
            paths.DEVICE_PROFILES.read_text(encoding="utf-8-sig"),
            object_pairs_hook=_unique_keys,
        )
    )
