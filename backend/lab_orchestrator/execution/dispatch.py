"""Reserve a route and commit intent before handing a command to its driver."""

import json
from uuid import uuid4

from ..persistence.models import Command, Lock, Plate, Run, Step
from ..core.serialization import encode


class Dispatch:
    def _next_command_id(self, db):
        """在命令预留事务中递增，回滚时同步撤销取号。"""
        run_id = db.one(Run, columns=(Run.id,))[0]
        if not run_id.startswith("run_"):
            return str(uuid4())
        number = self.store.meta("last_command_number", 0) + 1
        self.store.set_meta("last_command_number", number)
        return f"{run_id}_cmd_{number:06d}"

    def _bind_route(self, db, step, route):
        """
        将选中的转运目标同步到入站、处理和出站步骤及工作流定义。
        Args:
            db (Database): 当前事务使用的数据库连接。
            step (dict): 包含设备、样品板和动作参数的步骤定义。
            route (tuple 或 None): 处理步骤标识、出站步骤标识及候选板位，无备选路线时为空。
        Returns:
            None: 无返回值。
        """
        process_id, departure_id, _ = route
        location = step["target"]
        device_id = self.scheduler.locations[location]["device_id"]
        updates = {
            step["id"]: {"target": location},
            process_id: {"location": location, "device_id": device_id},
            departure_id: {"source": location},
        }
        workflow = self.workflow()
        for definition in workflow["steps"]:
            if definition["id"] in updates:
                definition.update(updates[definition["id"]])
                db.change(Step, Step.id == definition["id"], body=encode(definition))
        db.change(Run, body=encode(workflow))
        self.store.event(
            self.now,
            "auto_device_assigned",
            process_id,
            {"device_id": device_id, "location": location},
        )

    def _reserve(self, step, route):
        """
        在事务中选择路线、锁定资源并登记命令。
        Args:
            step (dict): 包含设备、样品板和动作参数的步骤定义。
            route (tuple 或 None): 处理步骤标识、出站步骤标识及候选板位，无备选路线时为空。
        Returns:
            tuple 或 None: 命令标识和实际选中的步骤，存在冲突时返回 None。
        """
        with self.store.transaction() as db:
            held = {row["resource"] for row in db.rows(Lock, columns=(Lock.resource,))}
            plates = db.rows(Plate, order_by=(Plate.position_order, Plate.id))
            positions = {plate["id"]: plate["location"] for plate in plates}
            certainty = {plate["id"]: plate["certainty"] for plate in plates}
            chosen, required, reason, _ = self.scheduler.choose_route(
                step, route, held, positions, certainty
            )
            if reason:
                return None
            if chosen is not step:
                self._bind_route(db, chosen, route)
                step = chosen
            command_id = self._next_command_id(db)
            attempt = (
                db.maximum(Command, Command.attempt, Command.step_id == step["id"]) + 1
            )
            db.add(
                Command,
                id=command_id,
                step_id=step["id"],
                state="dispatching",
                started=self.now,
                resources=encode(required),
                attempt=attempt,
            )
            db.add_many(
                Lock, [dict(resource=r, command_id=command_id) for r in required]
            )
            db.change(Step, Step.id == step["id"], state="dispatching")
            if step["kind"] == "transport":
                db.change(Plate, Plate.id == step["plate_id"], certainty="unknown")
            self.store.event(
                self.now,
                "command_intent",
                step["id"],
                {"command_id": command_id, "resources": required},
            )
        return command_id, step

    def _dispatch_ready(self):
        """
        检查待执行步骤的依赖和资源，预留成功后向设备派发命令。
        Args:
            无。
        Returns:
            None: 无返回值。
        """
        db = self.store.db
        if self.run_state() != "running":
            return
        rows = db.rows(Step, order_by=(Step.id,))
        states = {row["id"]: row["state"] for row in rows}
        definitions = (
            json.loads(row["body"]) for row in rows if row["state"] == "pending"
        )
        routes = self.scheduler.automatic_routes(self.workflow())
        for step, dependencies in self.scheduler.pending_steps(definitions, states):
            if dependencies:
                continue
            reservation = self._reserve(step, routes.get(step["id"]))
            if reservation is None:
                continue
            command_id, step = reservation
            try:
                self.simulator.submit(command_id, step, self.now)
            except Exception as exc:
                with self.store.transaction():
                    db.change(Command, Command.id == command_id, state="reconciling")
                    db.change(Step, Step.id == step["id"], state="reconciling")
                    self.store.event(
                        self.now,
                        "reconciling",
                        step["id"],
                        {"command_id": command_id, "reason": str(exc)},
                    )
                self._poll()
                if db.one(Run, columns=(Run.state,))[0] == "blocked":
                    break
            else:
                with self.store.transaction():
                    db.change(Command, Command.id == command_id, state="running")
                    db.change(Step, Step.id == step["id"], state="running")
                    self.store.event(
                        self.now,
                        "command_accepted",
                        step["id"],
                        {"command_id": command_id},
                    )
