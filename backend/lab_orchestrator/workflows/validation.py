"""Dependency, plate capacity and physical-route validation."""

import math
import re
from collections import Counter, deque


def require(condition, message):
    if not condition:
        raise ValueError(message)


def index(items, name):
    require(isinstance(items, list) and bool(items), f"{name} must be a non-empty list")
    result = {}
    for item in items:
        require(isinstance(item, dict), f"{name} entries must be objects")
        key = item.get("id")
        require(isinstance(key, str) and bool(key.strip()), f"{name}: missing id")
        require(key not in result, f"{name}: duplicate id {key}")
        result[key] = item
    return result


def step_devices(step, locations):
    positions = (
        [step["source"], step["target"]]
        if step["kind"] == "transport"
        else [step["location"]]
    )
    return {step["device_id"], *(locations[pos]["device_id"] for pos in positions)} - {
        None
    }


def plate_capacity(location, devices):
    owner = devices.get(location["device_id"], {})
    default = None if owner.get("kind") in ("stack", "fridge") else 1
    return location.get("plate_capacity", default)


def require_available_route(cell, workflow):
    locations = {location["id"]: location for location in cell["locations"]}
    unavailable = {
        device["id"] for device in cell["devices"] if device["state"] != "idle"
    }
    for step in workflow["steps"]:
        blocked = unavailable & step_devices(step, locations)
        require(
            not blocked,
            f"步骤 {step['id']}：设备不可用（{'、'.join(sorted(blocked))}）",
        )


def resources_for(cell, step):
    """Compute all resources required for an atomic reservation."""
    locations = {p["id"]: p for p in cell["locations"]}
    resources = {step["device_id"] + ".processing", "plate:" + step["plate_id"]}
    if step["kind"] == "transport":
        resources.update(cell["transport"]["shared_resources"])
        resources.add("location:" + step["device_id"] + ".slot1")
        positions = [step["source"], step["target"]]
    else:
        positions = [step["location"]]
    for position in positions:
        resources.add("location:" + position)
        owner = locations[position]["device_id"]
        if owner:
            resources.update([owner + ".port", owner + ".processing"])
        else:
            resources.add("buffer.port")
    return sorted(resources)


def dependency_order(steps):
    """Topological order plus ancestors; never use JSON array order as execution order."""
    children = {key: [] for key in steps}
    degree = {}
    for key, step in steps.items():
        deps = step.get("depends_on")
        require(
            isinstance(deps, list) and all(isinstance(d, str) for d in deps),
            "Dependencies must be step ids",
        )
        require(len(deps) == len(set(deps)), "Duplicate dependency")
        require(
            all(d in steps and d != key for d in deps), "Unknown or self dependency"
        )
        degree[key] = len(deps)
        for dep in deps:
            children[dep].append(key)
    ready = deque(key for key in steps if not degree[key])
    ordered = []
    while ready:
        key = ready.popleft()
        ordered.append(steps[key])
        for child in children[key]:
            degree[child] -= 1
            if not degree[child]:
                ready.append(child)
    require(len(ordered) == len(steps), "Workflow dependency cycle")
    return ordered


def depends_on(step, preceding, steps, rank):
    pending = list(step["depends_on"])
    visited = set()
    while pending:
        dependency = pending.pop()
        if dependency == preceding:
            return True
        if dependency not in visited and rank[dependency] > rank[preceding]:
            visited.add(dependency)
            pending.extend(steps[dependency]["depends_on"])
    return False


def validate(cell, flow):
    """Reject unsupported definitions before creating any execution state."""
    try:
        _validate(cell, flow)
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError(f"Malformed configuration: {exc}") from exc


def _schema(obj, name):
    require(isinstance(obj, dict), f"{name} must be an object")
    require(obj.get("schema_version") == 1, f"{name}: unsupported schema")
    require(obj.get("simulation_only") is True, "Only simulation_only=true supported")


def normalize_custom_actions(actions):
    require(isinstance(actions, list), "自定义能力必须是列表")
    normalized = []
    seen = set()
    for action in actions:
        require(isinstance(action, dict) and set(action) == {"id", "name"}, "自定义能力格式无效")
        slug = action["id"]
        name = action["name"]
        require(isinstance(slug, str), "请填写能力标识")
        slug = slug.strip().removeprefix("custom.")
        require(re.fullmatch(r"[a-z][a-z0-9_-]{0,39}", slug), "能力标识须以小写字母开头，最多 40 位字母、数字、下划线或连字符")
        require(isinstance(name, str) and 0 < len(name.strip()) <= 100, "请填写动作名称（最多 100 字）")
        capability = "custom." + slug
        require(capability not in seen, "同一设备的能力标识不能重复")
        seen.add(capability)
        normalized.append({"id": capability, "name": name.strip()})
    return normalized


def validate_workcell(cell):
    _schema(cell, "workcell")
    require(
        isinstance(cell.get("station_id"), str) and cell["station_id"].strip(),
        "station_id required",
    )
    devices = index(cell["devices"], "devices")
    locations = index(cell["locations"], "locations")
    resources = index(cell["resources"], "resources")
    custom_names = {}
    for device in devices.values():
        require(device["driver"] == "simulated", "Real drivers are not supported")
        require(
            device["state"] in ("idle", "offline", "fault"), "Unsupported device state"
        )
        require(
            isinstance(device["capabilities"], list) and device["capabilities"],
            "Capabilities required",
        )
        actions = device.get("custom_actions", [])
        require(normalize_custom_actions(actions) == actions, "自定义能力必须使用规范的标识和名称")
        require(
            {cap for cap in device["capabilities"] if isinstance(cap, str) and cap.startswith("custom.")}
            == {action["id"] for action in actions},
            "自定义能力与动作配置不一致",
        )
        if device.get("kind") == "custom":
            model = device.get("model_name")
            require(isinstance(model, str) and 0 < len(model.strip()) <= 100, "请填写自定义型号名称（最多 100 字）")
            require(actions and device["capabilities"] == [action["id"] for action in actions],
                    "自定义模拟设备须配置自定义能力")
        for action in actions:
            require(custom_names.setdefault(action["id"], action["name"]) == action["name"],
                    f"能力 {action['id']} 已使用其他动作名称")
        require(
            isinstance(device["plate_types"], list) and device["plate_types"],
            "Plate types required",
        )
    for resource in resources.values():
        require(
            type(resource["capacity"]) is int and resource["capacity"] == 1,
            "Only capacity one supported",
        )
    for position in locations.values():
        require(position["capacity"] == 1, "Only single-slot locations supported")
        require(
            position["device_id"] is None or position["device_id"] in devices,
            "Location owner not found",
        )
        capacity = plate_capacity(position, devices)
        require(
            capacity is None or (type(capacity) is int and capacity >= 1),
            "板位存板容量必须为正整数或 null",
        )
        owner = devices.get(position["device_id"], {})
        require(
            capacity == 1 or owner.get("kind") in ("stack", "fridge"),
            "仅堆栈和存储点位支持存放多块样品板",
        )
    robot = cell["transport"]["robot_id"]
    require(
        robot in devices and robot + ".slot1" in locations,
        "Robot and gripper position required",
    )
    reachable = cell["transport"]["reachable_locations"]
    require(
        isinstance(reachable, list) and set(reachable) <= locations.keys(),
        "Unknown reachable location",
    )
    require(
        all(r in resources for r in cell["transport"]["shared_resources"]),
        "Unknown transport resource",
    )
    return devices, locations, resources


def _validate(cell, flow):
    devices, locations, resources = validate_workcell(cell)
    _schema(flow, "workflow")
    require(
        isinstance(flow.get("definition_id"), str) and flow["definition_id"].strip(),
        "definition_id required",
    )
    require(
        type(flow.get("version")) is int and flow["version"] > 0,
        "Positive workflow version required",
    )
    plates = index(flow["plates"], "plates")
    steps = index(flow["steps"], "steps")
    robot = cell["transport"]["robot_id"]
    reachable = cell["transport"]["reachable_locations"]
    occupancy = {"initial_location": Counter(), "final_location": Counter()}
    barcodes = set()
    for plate in plates.values():
        require(
            isinstance(plate["barcode"], str) and plate["barcode"].strip(),
            "Barcode required",
        )
        require(plate["barcode"] not in barcodes, "Duplicate barcode")
        barcodes.add(plate["barcode"])
        for key, counts in occupancy.items():
            require(plate[key] in locations, "Unknown plate location")
            location = locations[plate[key]]
            require(
                plate["type"] in location["plate_types"],
                "Unsupported plate at location",
            )
            capacity = plate_capacity(location, devices)
            counts[location["id"]] += 1
            require(
                capacity is None or counts[location["id"]] <= capacity,
                f"{'初始' if key == 'initial_location' else '最终'}板位 {location['id']} 超出存板容量 {capacity}",
            )
    ordered = dependency_order(steps)
    rank = {step["id"]: index for index, step in enumerate(ordered)}
    last = {}
    current = {p: plate["initial_location"] for p, plate in plates.items()}
    known = (
        set(resources)
        | {"location:" + p for p in locations}
        | {"plate:" + p for p in plates}
    )
    for step in ordered:
        plate_id = step["plate_id"]
        device_id = step["device_id"]
        require(plate_id in plates and device_id in devices, "Unknown plate/device")
        require(step["kind"] in ("transport", "process"), "Unsupported step kind")
        require(
            step["capability"] in devices[device_id]["capabilities"],
            "Capability mismatch",
        )
        require(
            plates[plate_id]["type"] in devices[device_id]["plate_types"],
            "Device plate type mismatch",
        )
        require(
            plate_id not in last or depends_on(step, last[plate_id], steps, rank),
            "Operations on the same plate must be ordered by dependencies",
        )
        for field in ("estimated_duration_s", "timeout_s"):
            n = step[field]
            require(
                type(n) in (int, float) and math.isfinite(n) and n > 0,
                "Duration must be positive and finite",
            )
        require(
            step["timeout_s"] >= step["estimated_duration_s"],
            "Timeout shorter than simulated duration",
        )
        require(isinstance(step["parameters"], dict), "Parameters must be an object")
        if step["kind"] == "transport":
            require(
                device_id == robot and step["capability"] == "plate.transport",
                "Wrong transport robot",
            )
            source, target = step["source"], step["target"]
            require(
                source in reachable and target in reachable and source != target,
                "Unreachable transport",
            )
            require(
                source == current[plate_id], "Transport source breaks the plate route"
            )
            require(
                plates[plate_id]["type"] in locations[target]["plate_types"],
                "Target plate type mismatch",
            )
            require(
                step["parameters"] == {}, "Transport parameters unsupported in v0.1"
            )
            current[plate_id] = target
        else:
            location = step["location"]
            require(
                location == current[plate_id], "Process location breaks the plate route"
            )
            require(
                locations[location]["device_id"] == device_id,
                "Process device does not own location",
            )
            param = (
                "expected_barcode"
                if step["capability"] == "identity.scan"
                else "method_id"
            )
            require(
                set(step["parameters"]) == {param}, "Unsupported simulation parameters"
            )
            require(
                isinstance(step["parameters"][param], str)
                and step["parameters"][param].strip(),
                "Parameter required",
            )
            if param == "expected_barcode":
                require(
                    step["parameters"][param] == plates[plate_id]["barcode"],
                    "Expected barcode mismatch",
                )
        require(set(resources_for(cell, step)) <= known, "Missing required resource")
        last[plate_id] = step["id"]
    require(set(last) == set(plates), "Every plate needs a route")
    require(
        all(current[p] == plate["final_location"] for p, plate in plates.items()),
        "Incorrect final location",
    )
