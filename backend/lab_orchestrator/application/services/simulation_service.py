"""Import and maintain simulation workflows."""

import json

from ...execution.controls import ConflictError
from ...persistence.repositories import utc
from ...workflows.recipes import compile_recipe
from ..station import Station
from .identifiers import next_number


class SimulationService:
    def __init__(self, station: Station):
        """
        初始化当前工作站的模拟流程服务。
        Args:
            station (Station): 控制线程持有的工作站及其当前批次。
        Returns:
            None: 无返回值。
        """
        self.station = station

    def seed(self):
        """
        在工作站首次初始化事务中导入模拟流程并记录加载错误。
        Args:
            无。
        Returns:
            None: 无返回值。
        """
        simulations, errors = self._seed_simulations()
        for record in simulations:
            self.station.panel.put_recipe(record, simulation=True)
        self.station.panel.set_meta("seed_errors", errors)

    def _seed_simulations(self):
        # Template visibility depends on the topology, while preview checks live availability.
        """
        读取指定目录的模拟流程，检查重复版本并收集加载错误。
        Args:
            无。
        Returns:
            tuple: 依次为成功加载的记录列表和错误消息列表。
        """
        if self.station.simulations_path is None:
            return [], []
        topology = {
            **self.station.cell,
            "devices": [
                {**device, "state": "idle"} for device in self.station.cell["devices"]
            ],
        }
        records = []
        errors = []
        sources = {}
        try:
            files = sorted(
                path
                for path in self.station.simulations_path.iterdir()
                if path.suffix.lower() == ".json"
            )
        except OSError as exc:
            return [], [
                f"无法读取模拟流程目录 {self.station.simulations_path.name}：{exc.strerror}"
            ]
        for path in files:
            try:
                recipe = json.loads(path.read_text(encoding="utf-8-sig"))
                if (
                    not isinstance(recipe, dict)
                    or not isinstance(recipe.get("id"), str)
                    or not recipe["id"]
                ):
                    raise ValueError("请填写流程标识 id")
                # Exported user templates must not alias their editable database versions.
                if not recipe["id"].startswith("builtin_"):
                    recipe["id"] = "builtin_" + recipe["id"]
                for op in recipe.get("operations") or []:
                    if (
                        isinstance(op, dict)
                        and op.get("capability") == "plate.transport"
                        and not op.get("device_id")
                    ):
                        op["device_id"] = topology["transport"]["robot_id"]
                compile_recipe(topology, recipe)
                key = (recipe["id"], recipe["version"])
                if key in sources:
                    raise ValueError(f"流程标识和版本与 {sources[key]} 重复")
                sources[key] = path.name
                records.append({"recipe": recipe, "builtin": True, "file": path.name})
            except json.JSONDecodeError as exc:
                errors.append(
                    f"{path.name}：JSON 格式错误，第 {exc.lineno} 行，第 {exc.colno} 列"
                )
            except (OSError, ValueError, TypeError, RecursionError) as exc:
                errors.append(f"{path.name}：{exc}")
        return records, errors

    def change(self, action, payload):
        """
        检查版本并新增、更新或删除模拟流程。
        Args:
            action (str): 模拟流程的创建、更新或删除操作名。
            payload (dict): 操作人、预期版本及操作所需的流程信息。
        Returns:
            dict: 保存后的记录，删除时仅含流程标识。
        """
        actor, expected = payload.get("actor"), payload.get("expected_version")
        if (
            not isinstance(actor, str)
            or not 1 <= len(actor.strip()) <= 100
            or type(expected) is not int
        ):
            raise ValueError("请提供操作人和流程版本")
        recipe_id = payload.get("recipe_id")
        if action == "create_simulation":
            if expected != 0:
                raise ValueError("新建模拟流程的版本应为 0")
            panel = self.station.panel
            number = next_number(
                "builtin_", panel.recipe_ids(), panel.meta("last_builtin_number", 0)
            )
            recipe_id = f"builtin_{number:03d}"
        else:
            versions = [
                r["recipe"]["version"]
                for r in self.station.panel.recipes(True)
                if r["recipe"]["id"] == recipe_id
            ]
            if expected not in versions:
                raise ConflictError("模拟流程已更新或删除，请重新加载")
        if action != "delete_simulation":
            recipe = payload.get("recipe")
            if not isinstance(recipe, dict):
                raise ValueError("请提供模拟流程")
            version = 1 if action == "create_simulation" else max(versions) + 1
            recipe = {**recipe, "id": recipe_id, "version": version}
            compile_recipe(self.station.cell, recipe)
            record = dict(recipe=recipe, builtin=True, actor=actor, saved_at=utc())
        with self.station.panel.transaction():
            if action == "create_simulation":
                self.station.panel.set_meta("last_builtin_number", number)
            elif action == "delete_simulation":
                # 保存旧工作站首次删除的编号，避免新流程重新占用。
                last = self.station.panel.meta("last_builtin_number", 0)
                high = next_number("builtin_", {recipe_id}, last) - 1
                self.station.panel.set_meta("last_builtin_number", high)
            if action != "create_simulation":
                self.station.panel.remove_simulation(recipe_id, expected)
            if action != "delete_simulation":
                self.station.panel.put_recipe(record, True)
            self.station.panel.audit(actor, action, dict(payload, recipe_id=recipe_id))
        return {"recipe_id": recipe_id} if action == "delete_simulation" else record
