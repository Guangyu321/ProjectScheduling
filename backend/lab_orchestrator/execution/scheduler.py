"""Evaluate whether a workflow step can be dispatched from current station facts."""

from ..workflows.recipes import FINAL_LOCATION, NEXT_DEVICE, TRANSPORT_CAPABILITY
from ..workflows.validation import plate_capacity, resources_for, step_devices

SATISFIED_STEP_STATES = ("succeeded", "continued", "skipped")


class Scheduler:
    def __init__(self, workcell):
        """
        按工作站配置建立设备、板位、容量、可达范围和资源索引。
        Args:
            workcell (dict): 工作站的设备、板位、资源和转运配置。
        Returns:
            None: 无返回值。
        """
        self.workcell = workcell
        self.devices = {device["id"]: device for device in workcell["devices"]}
        self.locations = {
            location["id"]: location for location in workcell["locations"]
        }
        self.plate_capacities = {
            key: plate_capacity(location, self.devices)
            for key, location in self.locations.items()
        }
        self.stack_ports = {
            key
            for key, location in self.locations.items()
            if self.devices.get(location["device_id"], {}).get("kind") == "stack"
        }
        self.reachable = workcell["transport"]["reachable_locations"]
        self.resources = {resource["id"] for resource in workcell["resources"]}
        self.device_states = {}
        self.grouped = False
        self.peer_locks = set()
        self.peer_positions = []
        self.earlier_stacks = set()

    @staticmethod
    def pending_steps(definitions, states):
        """
        按传入顺序逐个列出待执行步骤及其尚未满足的依赖。
        Args:
            definitions (Iterable[dict]): 按检查顺序提供的待执行步骤定义。
            states (dict): 步骤标识到当前状态的映射。
        Returns:
            Iterator[tuple]: 每次产生步骤定义和未满足的前置步骤标识列表。
        """
        for step in definitions:
            waiting = [
                dependency
                for dependency in step["depends_on"]
                if states[dependency] not in SATISFIED_STEP_STATES
            ]
            yield step, waiting

    def requirements(self, step):
        """
        计算派发步骤前需一次性预留的资源。
        Args:
            step (dict): 包含设备、样品板和动作参数的步骤定义。
        Returns:
            list: 排序后的资源标识。
        """
        return resources_for(self.workcell, step)

    def has_capacity(self, location, positions):
        """
        按现有样品板位置检查指定板位的容量。
        Args:
            location (str): 目标板位标识。
            positions (Iterable[str]): 已占用的板位标识，每块样品板对应一项。
        Returns:
            bool: 板位容量不限或当前占用数小于上限时为 True。
        """
        capacity = self.plate_capacities[location]
        return (
            capacity is None
            or (
                sum(position == location for position in positions)
                + self.peer_positions.count(location)
            )
            < capacity
        )

    def automatic_routes(self, workflow):
        """
        为并行流程中未绑定设备的处理步骤查找可替换的转运路线。
        Args:
            workflow (dict 或 None): 包含模板、样品板和步骤的工作流。
        Returns:
            dict: 由入站步骤标识索引的处理步骤、出站步骤和候选板位，无可选路线时为空。
        """
        recipe = (workflow or {}).get("recipe")
        if (
            not isinstance(recipe, dict)
            or (not self.grouped and recipe.get("execution_mode") != "parallel")
            or not isinstance(recipe.get("operations"), list)
        ):
            return {}
        operations = {
            op["id"]: op
            for op in recipe["operations"]
            if isinstance(op, dict) and isinstance(op.get("id"), str)
        }
        types = {plate["id"]: plate["type"] for plate in workflow["plates"]}
        steps = {step["id"]: step for step in workflow["steps"]}
        next_move = {}
        for step in steps.values():
            if step["kind"] != "transport" or len(step["depends_on"]) != 1:
                continue
            suffix = step["id"].removeprefix(step["plate_id"] + ".")
            op = operations.get(suffix, {})
            uses_current_position = (
                op.get("capability") == TRANSPORT_CAPABILITY
                and not op.get("source")
                and op.get("target") in (step["target"], FINAL_LOCATION, NEXT_DEVICE)
            )
            if suffix.startswith("move_to_") or uses_current_position:
                next_move[step["depends_on"][0]] = step
        routes = {}
        for process in steps.values():
            plate = process["plate_id"]
            suffix = process["id"].removeprefix(plate + ".")
            op = operations.get(suffix, {})
            if (
                process["kind"] != "process"
                or process["capability"].startswith("storage.")
                or op.get("capability") != process["capability"]
                or op.get("device_id")
                or op.get("location")
            ):
                continue
            dependencies = process["depends_on"]
            arrival = steps.get(dependencies[0]) if len(dependencies) == 1 else None
            departure = next_move.get(process["id"])
            if (
                not arrival
                or arrival["kind"] != "transport"
                or arrival["plate_id"] != plate
                or not departure
                or departure["plate_id"] != plate
            ):
                continue
            arrival_suffix = arrival["id"].removeprefix(plate + ".")
            if (
                arrival_suffix != f"move_to_{suffix}"
                and operations.get(arrival_suffix, {}).get("target") != NEXT_DEVICE
            ):
                continue
            slots = []
            for location in self.reachable:
                if location in (arrival["source"], departure["target"]):
                    continue
                slot = self.locations[location]
                device = self.devices.get(slot["device_id"])
                if (
                    device
                    and process["capability"] in device["capabilities"]
                    and types[plate] in slot["plate_types"]
                    and types[plate] in device["plate_types"]
                    and {device["id"] + ".processing", device["id"] + ".port"}
                    <= self.resources
                ):
                    slots.append(location)
            routes[arrival["id"]] = (process["id"], departure["id"], slots)
        return routes

    def choose_route(self, step, route, held, positions, certainty):
        """
        检查原路线，在设备、资源或目标板位冲突时尝试其他可用板位。
        Args:
            step (dict): 包含设备、样品板和动作参数的步骤定义。
            route (tuple 或 None): 处理步骤标识、出站步骤标识及候选板位，无备选路线时为空。
            held (set): 已被锁定的资源标识集合。
            positions (dict): 样品板标识到所在板位的映射。
            certainty (dict): 各样品板的位置确认状态。
        Returns:
            tuple: 选中的步骤、所需资源、冲突原因和等待对象列表。
        """
        required = self.requirements(step)
        reason, waiting = self.reservation_conflict(
            step, required, held, positions, certainty
        )
        if reason in ("devices", "resources", "target_occupied") and route:
            for location in route[2]:
                if location == step["target"]:
                    continue
                alternative = {**step, "target": location}
                resources = self.requirements(alternative)
                conflict, _ = self.reservation_conflict(
                    alternative, resources, held, positions, certainty
                )
                if not conflict:
                    return alternative, resources, None, []
        return step, required, reason, waiting

    def reservation_conflict(self, step, required, held, positions, certainty):
        """
        按检查顺序查找第一个阻止资源预留的条件。
        Args:
            step (dict): 包含设备、样品板和动作参数的步骤定义。
            required (list): 当前步骤需要预留的资源标识。
            held (set): 已被锁定的资源标识集合。
            positions (dict): 样品板标识到所在板位的映射。
            certainty (dict): 各样品板的位置确认状态。
        Returns:
            tuple: 冲突原因和相关标识列表，无冲突时为 (None, [])。
        """
        transport = step["kind"] == "transport"
        source = step["source"] if transport else step["location"]
        owners = step_devices(step, self.locations)
        unavailable = sorted(
            owner
            for owner in owners
            if self.device_states.get(owner, self.devices[owner]["state"]) != "idle"
        )
        if unavailable:
            return "devices", unavailable
        reserved = [
            resource
            for resource in required
            if resource in held or resource in self.peer_locks
        ]
        if reserved:
            return "resources", reserved
        if transport:
            gripper = step["device_id"] + ".slot1"
            if gripper in self.peer_positions:
                return "gripper_occupied", [gripper]
            occupant = next(
                (plate for plate, position in positions.items() if position == gripper),
                None,
            )
            if occupant is not None and (
                occupant != step["plate_id"] or source != gripper
            ):
                return "gripper_occupied", [gripper]
        plate = step["plate_id"]
        if certainty[plate] != "known":
            return "position_unknown", [plate]
        if positions[plate] != source:
            return "source_position", [source]
        if source in self.earlier_stacks:
            return "stack_queue", [source]
        if source in self.stack_ports:
            head = next(
                plate_id
                for plate_id, position in positions.items()
                if position == source
            )
            if plate != head:
                return "stack_queue", [head]
        if transport and not self.has_capacity(step["target"], positions.values()):
            return "target_occupied", [step["target"]]
        return None, []

    def inspect(
        self, definitions, states, *, run_state, locks, positions, certainty, routes
    ):
        """
        分析各步骤的可派发状态，保留未满足的依赖和资源等待信息。
        Args:
            definitions (Iterable[dict]): 按检查顺序提供的待执行步骤定义。
            states (dict): 步骤标识到当前状态的映射。
            run_state (str): 批次当前运行状态。
            locks (list): 当前已持有的资源锁记录。
            positions (dict): 样品板标识到所在板位的映射。
            certainty (dict): 各样品板的位置确认状态。
            routes (dict): 按入站步骤标识索引的备选路线。
        Returns:
            list: 含步骤标识、状态、等待原因和等待对象的记录列表。
        """
        held = {lock["resource"] for lock in locks}
        entries = {
            step_id: {
                "id": step_id,
                "status": status,
                "reason": None,
                "waiting_for": [],
            }
            for step_id, status in states.items()
        }
        for step, dependencies in self.pending_steps(definitions, states):
            if run_state != "running":
                reason, waiting = "run_" + run_state, []
            elif dependencies:
                reason, waiting = "dependencies", dependencies
            else:
                _, _, reason, waiting = self.choose_route(
                    step, routes.get(step["id"]), held, positions, certainty
                )
            entries[step["id"]].update(
                status="waiting" if reason else "ready",
                reason=reason,
                waiting_for=waiting,
            )
        return list(entries.values())
