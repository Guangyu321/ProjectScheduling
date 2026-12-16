"""Dependency, plate capacity and physical-route validation."""

import math
import re
from collections import Counter, deque


def require(condition, message):
    """
    检查条件，未满足时抛出包含指定消息的 ValueError。
    Args:
        condition (bool): 要求成立的条件。
        message (str): 校验失败时的错误消息。
    Returns:
        None: 无返回值。
    """
    if not condition:
        raise ValueError(message)


def index(items, name):
    """
    校验记录标识并构造索引，拒绝重复标识。
    Args:
        items (list): 含 id 字段的记录列表。
        name (str): 用于定位错误的集合名称。
    Returns:
        dict: 从唯一标识到原始记录的映射。
    """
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
    """
    收集步骤执行设备及涉及板位所属的设备。
    Args:
        step (dict): 包含设备、样品板和动作参数的步骤定义。
        locations (dict): 按板位标识索引的配置。
    Returns:
        set: 去重后的设备标识集合。
    """
    positions = (
        [step["source"], step["target"]]
        if step["kind"] == "transport"
        else [step["location"]]
    )
    return {step["device_id"], *(locations[pos]["device_id"] for pos in positions)} - {
        None
    }


def plate_capacity(location, devices):
    """
    读取板位容量，堆栈和冰箱默认不限量，其他板位默认容纳一块板。
    Args:
        location (dict): 板位定义及可选的容量设置。
        devices (dict): 按设备标识索引的配置。
    Returns:
        int 或 None: 可容纳的样品板数，None 表示不限量。
    """
    owner = devices.get(location["device_id"], {})
    default = None if owner.get("kind") in ("stack", "fridge") else 1
    return location.get("plate_capacity", default)


def require_available_route(cell, workflow):
    """
    检查工作流中所有步骤涉及的设备是否均处于空闲状态。
    Args:
        cell (dict): 工作站的设备、板位、资源和转运配置。
        workflow (dict): 包含样品板、执行步骤和依赖关系的工作流。
    Returns:
        None: 无返回值。
    """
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
    """
    计算步骤需要一次性预留的全部资源。
    Args:
        cell (dict): 工作站的设备、板位、资源和转运配置。
        step (dict): 包含设备、样品板和动作参数的步骤定义。
    Returns:
        list: 去重并排序后的资源标识。
    """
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
    """
    按步骤依赖进行拓扑排序并检查环路。
    Args:
        steps (dict): 以步骤标识为键的步骤定义索引。
    Returns:
        list: 前置步骤排在依赖它的步骤之前的定义列表。
    """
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
    """
    沿前置关系检查步骤是否直接或间接依赖指定步骤。
    Args:
        step (dict): 包含设备、样品板和动作参数的步骤定义。
        preceding (str): 要查找的前置步骤标识。
        steps (dict): 以步骤标识为键的步骤定义索引。
        rank (dict): 步骤标识对应的拓扑顺序编号。
    Returns:
        bool: 依赖路径存在时为 True。
    """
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
    """
    创建执行状态前检查工作站配置和工作流，拒绝不支持的定义。
    Args:
        cell (dict): 工作站的设备、板位、资源和转运配置。
        flow (dict): 待验证的工作流定义。
    Returns:
        None: 无返回值。
    """
    try:
        _validate(cell, flow)
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError(f"Malformed configuration: {exc}") from exc


def _schema(obj, name):
    """
    检查定义是否为版本 1 且仅用于模拟的对象。
    Args:
        obj (dict): 工作站或工作流定义。
        name (str): 报错时显示的定义名称。
    Returns:
        None: 无返回值。
    """
    require(isinstance(obj, dict), f"{name} must be an object")
    require(obj.get("schema_version") == 1, f"{name}: unsupported schema")
    require(obj.get("simulation_only") is True, "Only simulation_only=true supported")


def normalize_custom_actions(actions):
    """
    校验自定义动作的名称、标识和唯一性并统一字段格式。
    Args:
        actions (list): 设备配置中的自定义动作列表。
    Returns:
        list: 规范化的自定义动作定义。
    """
    require(isinstance(actions, list), "自定义能力必须是列表")
    normalized = []
    seen = set()
    for action in actions:
        require(
            isinstance(action, dict) and set(action) == {"id", "name"},
            "自定义能力格式无效",
        )
        slug = action["id"]
        name = action["name"]
        require(isinstance(slug, str), "请填写能力标识")
        slug = slug.strip().removeprefix("custom.")
        require(
            re.fullmatch(r"[a-z][a-z0-9_-]{0,39}", slug),
            "能力标识须以小写字母开头，最多 40 位字母、数字、下划线或连字符",
        )
        require(
            isinstance(name, str) and 0 < len(name.strip()) <= 100,
            "请填写动作名称（最多 100 字）",
        )
        capability = "custom." + slug
        require(capability not in seen, "同一设备的能力标识不能重复")
        seen.add(capability)
        normalized.append({"id": capability, "name": name.strip()})
    return normalized


def validate_workcell(cell):
    """
    检查设备、板位、资源和机械臂可达范围之间的引用关系。
    Args:
        cell (dict): 工作站的设备、板位、资源和转运配置。
    Returns:
        tuple: 依次为按标识索引的设备、板位和资源字典。
    """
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
        require(
            normalize_custom_actions(actions) == actions,
            "自定义能力必须使用规范的标识和名称",
        )
        require(
            {
                cap
                for cap in device["capabilities"]
                if isinstance(cap, str) and cap.startswith("custom.")
            }
            == {action["id"] for action in actions},
            "自定义能力与动作配置不一致",
        )
        if device.get("kind") == "custom":
            model = device.get("model_name")
            require(
                isinstance(model, str) and 0 < len(model.strip()) <= 100,
                "请填写自定义型号名称（最多 100 字）",
            )
            require(
                actions
                and device["capabilities"] == [action["id"] for action in actions],
                "自定义模拟设备须配置自定义能力",
            )
        for action in actions:
            require(
                custom_names.setdefault(action["id"], action["name"]) == action["name"],
                f"能力 {action['id']} 已使用其他动作名称",
            )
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
    """
    校验样品板、步骤依赖、转运路线、设备能力和资源约束。
    Args:
        cell (dict): 工作站的设备、板位、资源和转运配置。
        flow (dict): 待验证的工作流定义。
    Returns:
        None: 无返回值。
    """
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
