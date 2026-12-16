"""Compose experiment operations into executable workflows; no hardware drivers."""

import copy
from collections import Counter
import math
from pathlib import Path
import re
from uuid import uuid4

from .recipe_program import MAX_ACTIONS, expand_program, parse_program, validate_control
from .validation import require, index, require_available_route, validate

TRANSPORT_CAPABILITY = "plate.transport"
NEXT_DEVICE = "$next"
FINAL_LOCATION = "$final"
LABELS = {
    TRANSPORT_CAPABILITY: ("机械臂转运", "", 2),
    "identity.scan": ("扫码", "SIM_SCAN_V1", 1),
    "liquid.transfer": ("移液", "SIM_PIPETTE_V1", 8),
    "plate.seal": ("封膜", "SIM_SEAL_V1", 4),
    "plate.peel": ("撕膜", "SIM_PEEL_V1", 4),
    "plate.shake": ("振荡", "SIM_SHAKE_V1", 6),
    "plate.centrifuge": ("离心（动作模拟）", "SIM_CENTRIFUGE_V1", 8),
    "fluorescence.measure": ("荧光检测", "SIM_MEASURE_V1", 5),
    "storage.store": ("入库确认", "SIM_STORE_V1", 1),
    "storage.retrieve": ("出库确认", "SIM_RETRIEVE_V1", 1),
    "stack.present": ("耗材出板", "SIM_PRESENT_V1", 1),
}


def operation_catalog(cell):
    """
    汇总工作站支持的操作及其可选设备。
    Args:
        cell (dict): 工作站的设备、板位、资源和转运配置。
    Returns:
        list: 按能力分组的动作选项及设备信息。
    """
    robot_id = cell["transport"]["robot_id"]
    capabilities = {cap for d in cell["devices"] for cap in d["capabilities"]}
    custom_names = {
        action["id"]: action["name"]
        for device in cell["devices"]
        for action in device.get("custom_actions", [])
    }
    result = []
    for cap in sorted(
        capabilities,
        key=lambda cap: (cap != TRANSPORT_CAPABILITY, cap in custom_names, cap),
    ):
        label, method, duration = LABELS.get(
            cap, (custom_names.get(cap, cap), "SIM_METHOD_V1", 1)
        )
        devices = [
            d["id"]
            for d in cell["devices"]
            if cap in d["capabilities"]
            and (cap != TRANSPORT_CAPABILITY or d["id"] == robot_id)
        ]
        if not devices:
            continue
        result.append(
            {
                "capability": cap,
                "label": label,
                "method_id": method,
                "estimated_duration_s": duration,
                "timeout_s": duration + 10,
                "devices": devices,
            }
        )
    return result


def _identifier(value, label):
    """
    校验标识长度为 1 至 80 位且仅含英文字母、数字、下划线或连字符。
    Args:
        value (str): 待检查的标识。
        label (str): 错误消息中使用的字段名称。
    Returns:
        None: 无返回值。
    """
    require(
        isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,80}", value),
        f"{label}仅允许 1–80 位字母、数字、下划线或连字符",
    )


def compile_recipe(cell, recipe):
    """
    在不修改输入和运行状态的情况下将启用的流程动作绑定到设备。
    Args:
        cell (dict): 工作站的设备、板位、资源和转运配置。
        recipe (dict): 包含样品板和动作序列的流程模板。
    Returns:
        dict: 可交给执行引擎的工作流。
    """
    try:
        return _compile(cell, recipe)
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError(f"流程配置格式错误：{exc}") from exc


def _validate_action_fields(op, robot_id, reachable):
    """
    校验动作字段、时间参数及转运点位约束。
    Args:
        op (dict): 待处理的流程动作定义。
        robot_id (str): 工作站转运机械臂标识。
        reachable (set): 机械臂可达的板位标识集合。
    Returns:
        None: 无返回值。
    """
    is_transport = op.get("capability") == TRANSPORT_CAPABILITY
    action_fields = {"source", "target"} if is_transport else {"location", "method_id"}
    base_fields = {
        "id",
        "name",
        "custom",
        "enabled",
        "capability",
        "device_id",
        "estimated_duration_s",
        "timeout_s",
    }
    require(set(op) <= base_fields | action_fields, "实验步骤包含不支持的字段")
    action_name = op.get("name", "")
    require(
        isinstance(action_name, str) and len(action_name) <= 100,
        "动作名称必须是最多 100 字的文本",
    )
    custom = op.get("custom", False)
    require(type(custom) is bool, "自定义动作标记必须为布尔值")
    if custom:
        require(action_name.strip(), "请填写自定义动作名称")
    require(isinstance(op.get("capability"), str), "请选择实验能力")
    if not op.get("enabled", True):
        return
    if custom:
        require(op["capability"].strip(), f"动作「{action_name}」尚未绑定设备能力")
    fields = (
        ("device_id", "source", "target") if is_transport else ("device_id", "location")
    )
    for field in fields:
        require(isinstance(op.get(field, ""), str), f"{field} 必须是字符串")
    for field in ("estimated_duration_s", "timeout_s"):
        number = op.get(field)
        require(
            type(number) in (int, float)
            and 0 < number <= 86400
            and math.isfinite(number),
            "时长必须大于 0 且不超过 86400 秒",
        )
    require(op["timeout_s"] >= op["estimated_duration_s"], "超时时间不能小于预计时长")
    if is_transport:
        name = f"机械臂步骤 {op['id']}"
        require(
            op.get("device_id", "") in ("", robot_id), f"{name}：请选择工作站机械臂"
        )
        require(
            op.get("target") in reachable | {NEXT_DEVICE, FINAL_LOCATION},
            f"{name}：请选择可达的目标板位",
        )
        require(
            not op.get("source") or op["source"] in reachable, f"{name}：源板位不可达"
        )
    elif op["capability"] != "identity.scan":
        require(
            isinstance(op.get("method_id"), str)
            and 0 < len(op["method_id"].strip()) <= 200,
            "请填写方法标识（最多 200 字）",
        )


def validate_custom_action(cell, action):
    """
    独立校验动作库条目的设备能力、板位和参数，无需指定整条样品板路线。
    Args:
        cell (dict): 工作站的设备、板位、资源和转运配置。
        action (dict): 待加入动作库的自定义动作定义。
    Returns:
        None: 无返回值。
    """
    require(
        isinstance(action, dict) and action.get("custom") is True, "请提供自定义动作"
    )
    _identifier(action.get("id"), "动作标识")
    require(action.get("enabled", True) is True, "节点库动作必须启用")
    travel = cell["transport"]
    _validate_action_fields(
        action, travel["robot_id"], set(travel["reachable_locations"])
    )
    capability = action["capability"]
    entry = next(
        (item for item in operation_catalog(cell) if item["capability"] == capability),
        None,
    )
    require(entry is not None, "工作站不支持所选执行能力")
    device = action.get("device_id")
    require(not device or device in entry["devices"], "所选设备不支持此执行能力")
    if capability != TRANSPORT_CAPABILITY:
        location = action.get("location")
        devices = {device} if device else set(entry["devices"])
        require(
            any(
                slot["device_id"] in devices
                and (not location or location == slot["id"])
                for slot in cell["locations"]
            ),
            "操作板位与所选设备或执行能力不匹配",
        )


def _compile(cell, recipe):
    """
    按样品板展开流程并绑定设备，生成串行或并行的步骤依赖。
    Args:
        cell (dict): 工作站的设备、板位、资源和转运配置。
        recipe (dict): 包含样品板和动作序列的流程模板。
    Returns:
        dict: 含样品板、步骤和原始模板副本的工作流。
    """
    require(isinstance(recipe, dict), "流程必须是对象")
    require(
        not set(recipe)
        - {"id", "name", "version", "execution_mode", "plates", "operations"},
        "流程包含不支持的字段",
    )
    _identifier(recipe.get("id"), "流程标识")
    require(
        isinstance(recipe.get("name"), str) and 0 < len(recipe["name"].strip()) <= 100,
        "请填写流程名称（最多 100 字）",
    )
    require(
        type(recipe.get("version")) is int and recipe["version"] > 0,
        "流程版本必须是正整数",
    )
    mode = recipe.get("execution_mode", "serial")
    require(mode in ("serial", "parallel"), "执行模式必须是 serial 或 parallel")
    require(recipe.get("plates"), "请至少添加一块样品板")
    plates = index(recipe["plates"], "样品板")
    operations = index(recipe.get("operations"), "实验步骤")
    require(len(operations) <= 100, "每个模板最多 100 个流程节点")
    require(
        sum("control" not in op for op in operations.values()) <= MAX_ACTIONS,
        "每个模板最多 50 个设备步骤",
    )
    devices = index(cell["devices"], "devices")
    locations = index(cell["locations"], "locations")
    reachable = set(cell["transport"]["reachable_locations"])
    robot_id = cell["transport"]["robot_id"]
    for plate in plates.values():
        _identifier(plate["id"], "板标识")
        require(
            not set(plate)
            - {"id", "barcode", "type", "initial_location", "final_location"},
            "样品板包含不支持的字段",
        )
        for field in ("initial_location", "final_location"):
            require(plate[field] in locations, "样品板起止位置不存在")
    for op in operations.values():
        _identifier(op["id"], "步骤标识")
        require(
            op["id"] != "finish" and not op["id"].startswith("move_to_"),
            "步骤标识使用了系统保留前缀",
        )
        require(type(op.get("enabled", True)) is bool, "节点启用状态必须为布尔值")
        if "control" in op:
            validate_control(op)
            continue
        _validate_action_fields(op, robot_id, reachable)

    program = parse_program(list(operations.values()))
    plans = {
        plate_id: expand_program(program, plate) for plate_id, plate in plates.items()
    }
    require(any(plans.values()), "当前样品板和条件没有可执行的设备步骤")
    steps = []
    previous_plate_end = None
    assigned_duration = Counter()

    def process_candidates(op, plate, allowed_locations):
        """
        按动作能力、设备状态、板型及指定位置筛选处理板位。
        Args:
            op (dict): 待处理的流程动作定义。
            plate (dict): 含样品板标识、类型和条码的定义。
            allowed_locations (set): 本次允许使用的板位标识集合。
        Returns:
            list: 满足全部约束的候选板位配置。
        """
        candidates = [
            slot
            for slot in locations.values()
            if slot["id"] in allowed_locations
            and slot["device_id"] in devices
            and op["capability"] in devices[slot["device_id"]]["capabilities"]
            and devices[slot["device_id"]]["state"] == "idle"
            and plate["type"] in devices[slot["device_id"]]["plate_types"]
            and plate["type"] in slot["plate_types"]
            and (not op.get("device_id") or slot["device_id"] == op["device_id"])
            and (not op.get("location") or slot["id"] == op["location"])
        ]
        require(
            candidates,
            f"步骤 {op['id']}：没有满足 {op['capability']}、设备和板位约束的可用设备",
        )
        return candidates

    for plate in plates.values():
        current = plate["initial_location"]
        final = plate["final_location"]
        previous = previous_plate_end if mode == "serial" else None
        seen = set()
        repeated = 0

        def append_step(suffix, **fields):
            """
            为当前样品板构造步骤标识和前置依赖并追加到工作流。
            Args:
                suffix (str): 样品板标识之后的步骤编号。
                **fields (dict): 设备、动作、位置和时间等步骤字段。
            Returns:
                None: 无返回值。
            """
            nonlocal previous
            step = {
                "id": f"{plate['id']}.{suffix}",
                "plate_id": plate["id"],
                "depends_on": [previous] if previous else [],
                **fields,
            }
            steps.append(step)
            previous = step["id"]

        actions = plans[plate["id"]]
        for action_index, op in enumerate(actions):
            suffix = op["id"]
            if suffix in seen:
                repeated += 1
                suffix = f"repeat_{repeated}"
                while suffix in operations:
                    repeated += 1
                    suffix = f"repeat_{repeated}"
            seen.add(suffix)
            if op["capability"] == TRANSPORT_CAPABILITY:
                name = f"样品板 {plate['id']} 的机械臂步骤 {op['id']}"
                require(
                    current in reachable and op.get("source", "") in ("", current),
                    f"{name}：源板位与当前板位 {current} 不一致或不可达",
                )
                target = op["target"]
                if target == FINAL_LOCATION:
                    target = final
                elif target == NEXT_DEVICE:
                    following = (
                        actions[action_index + 1]
                        if action_index + 1 < len(actions)
                        else None
                    )
                    require(
                        following and following["capability"] != TRANSPORT_CAPABILITY,
                        f"{name}：选择「下一设备的板位」时，后面需接一条设备操作",
                    )
                    candidates = process_candidates(
                        following, plate, reachable - {current}
                    )
                    storage = following["capability"].startswith("storage.")
                    target = min(
                        candidates,
                        key=lambda slot: (
                            following["capability"] == "storage.store"
                            and slot["id"] != final,
                            (
                                assigned_duration[slot["device_id"]]
                                if mode == "parallel" and not storage
                                else 0
                            ),
                            slot["id"],
                        ),
                    )["id"]
                require(target in reachable, f"{name}：目标板位 {target} 不可达")
                require(target != current, f"{name}：目标板位与源板位相同")
                append_step(
                    suffix,
                    kind="transport",
                    capability=TRANSPORT_CAPABILITY,
                    device_id=robot_id,
                    source=current,
                    target=target,
                    parameters={},
                    estimated_duration_s=op["estimated_duration_s"],
                    timeout_s=op["timeout_s"],
                )
                current = target
                continue
            candidates = process_candidates(op, plate, reachable | {current})
            targets = {slot["id"] for slot in candidates}
            if current not in targets:
                label = LABELS.get(op["capability"], (op["capability"],))[0]
                target_text = "、".join(sorted(targets))
                raise ValueError(
                    f"样品板 {plate['id']} 的 {label}步骤（{op['id']}）：当前在 {current}，"
                    f"需要到达 {target_text}。请在此步骤前添加机械臂转运。"
                )
            device_id = locations[current]["device_id"]
            assigned_duration[device_id] += op["estimated_duration_s"]
            parameters = (
                {"expected_barcode": plate["barcode"]}
                if op["capability"] == "identity.scan"
                else {"method_id": op["method_id"]}
            )
            append_step(
                suffix,
                kind="process",
                capability=op["capability"],
                device_id=device_id,
                location=current,
                parameters=parameters,
                estimated_duration_s=op["estimated_duration_s"],
                timeout_s=op["timeout_s"],
            )
        require(
            current == final,
            f"样品板 {plate['id']} 在结束时仍位于 {current}，最终板位为 {final}。"
            "请在结束前添加机械臂转运。",
        )
        previous_plate_end = previous
    workflow = {
        "schema_version": 1,
        "simulation_only": True,
        "definition_id": recipe["id"],
        "name": recipe["name"],
        "version": recipe["version"],
        "plates": copy.deepcopy(recipe["plates"]),
        "steps": steps,
        "recipe": copy.deepcopy(recipe),
    }
    validate(cell, workflow)
    return workflow


def preview_recipe(cell, recipe):
    """
    使用隔离的临时表和无故障模拟设备预演实际调度过程。
    Args:
        cell (dict): 工作站的设备、板位、资源和转运配置。
        recipe (dict): 包含样品板和动作序列的流程模板。
    Returns:
        dict: 编译后的工作流、模拟时间线和统计摘要。
    """
    from ..persistence.database import preview_tables
    from ..execution.engine import Engine
    from ..devices.drivers import DeviceRouter, default_registry

    flow = compile_recipe(cell, recipe)
    require_available_route(cell, flow)
    definitions = {s["id"]: s for s in flow["steps"]}
    directory = Path("preview") / uuid4().hex
    with preview_tables():
        simulator = DeviceRouter(cell, directory / "devices", default_registry())
        engine = None
        try:
            engine = Engine(cell, directory / "runtime", simulator)
            engine.submit(flow, "preview")
            now = 0.0
            for _ in range(len(flow["steps"]) + 1):
                engine.tick(now)
                commands = engine.store.db.execute(
                    "SELECT * FROM commands WHERE scope_id=@scope_id ORDER BY started,step_id"
                ).fetchall()
                if (
                    engine.store.db.execute(
                        "SELECT state FROM runs WHERE scope_id=@scope_id"
                    ).fetchone()[0]
                    == "succeeded"
                ):
                    flow = engine.workflow()
                    definitions = {step["id"]: step for step in flow["steps"]}
                    timeline = [
                        {
                            "step_id": c["step_id"],
                            "device_id": definitions[c["step_id"]]["device_id"],
                            "plate_id": definitions[c["step_id"]]["plate_id"],
                            "started": c["started"],
                            "ended": c["ended"],
                        }
                        for c in commands
                    ]
                    return {
                        "workflow": flow,
                        "timeline": timeline,
                        "summary": {
                            "plates": len(flow["plates"]),
                            "operations": len(recipe["operations"]),
                            "processes": sum(
                                s["kind"] == "process" for s in flow["steps"]
                            ),
                            "steps": len(flow["steps"]),
                            "transports": sum(
                                s["kind"] == "transport" for s in flow["steps"]
                            ),
                            "duration_s": now,
                        },
                    }
                active = [c for c in commands if c["state"] == "running"]
                require(
                    active,
                    "流程预演发生资源或板位阻塞；请调整起止位置、步骤顺序，或改为逐板执行",
                )
                # Skip idle ticks but preserve the console's one-second dispatch cadence.
                now = max(
                    now + 1,
                    math.ceil(
                        min(
                            c["started"]
                            + definitions[c["step_id"]]["estimated_duration_s"]
                            for c in active
                        )
                    ),
                )
            raise ValueError("流程预演未能完成")
        finally:
            if engine:
                engine.close()
            simulator.close()
