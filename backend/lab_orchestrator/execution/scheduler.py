"""Evaluate whether a workflow step can be dispatched from current station facts."""

from ..workflows.recipes import FINAL_LOCATION, NEXT_DEVICE, TRANSPORT_CAPABILITY
from ..workflows.validation import plate_capacity, resources_for, step_devices


SATISFIED_STEP_STATES = ("succeeded", "continued", "skipped")


class Scheduler:
    def __init__(self, workcell):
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

    @staticmethod
    def pending_steps(definitions, states):
        """Preserve the order supplied by the execution store."""
        for step in definitions:
            waiting = [
                dependency
                for dependency in step["depends_on"]
                if states[dependency] not in SATISFIED_STEP_STATES
            ]
            yield step, waiting

    def requirements(self, step):
        return resources_for(self.workcell, step)

    def has_capacity(self, location, positions):
        capacity = self.plate_capacities[location]
        return (
            capacity is None
            or sum(position == location for position in positions) < capacity
        )

    def automatic_routes(self, workflow):
        recipe = (workflow or {}).get("recipe")
        if (
            not isinstance(recipe, dict)
            or recipe.get("execution_mode") != "parallel"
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
        """Return the first blocking condition and its IDs, or (None, [])."""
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
        reserved = [resource for resource in required if resource in held]
        if reserved:
            return "resources", reserved
        if transport:
            gripper = step["device_id"] + ".slot1"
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
