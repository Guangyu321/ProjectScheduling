"""Versioned templates, previews and custom operations."""

import copy
import re
from datetime import datetime, timezone

from ...execution.controls import ConflictError
from ...workflows.recipes import validate_custom_action
from ..station import Station
from .identifiers import next_number
from .preview import PreviewPlan


class RecipeService:
    def __init__(self, station: Station):
        """
        初始化当前工作站的流程模板服务。
        Args:
            station (Station): 控制线程持有的工作站及其当前批次。
        Returns:
            None: 无返回值。
        """
        self.station = station

    def validate_custom_action(self, payload):
        """
        根据工作站能力和板位约束校验自定义动作。
        Args:
            payload (dict): 含待校验动作 step 的请求。
        Returns:
            dict: 含通过校验的 step 字段的结果。
        """
        custom_action = payload.get("step")
        validate_custom_action(self.station.cell, custom_action)
        return {"step": custom_action}

    def save_custom_action(self, payload):
        """
        检查编号并将自定义动作保存到工作站动作库。
        Args:
            payload (dict): 含待保存动作 step 的请求。
        Returns:
            dict: 含已保存动作 step 的结果。
        """
        step = payload.get("step")
        with self.station.panel.transaction():
            actions = self.station.panel.meta("custom_actions", [])
            ids = {action["id"] for action in actions}
            if isinstance(step, dict) and "id" not in step:
                number = next_number("action_", ids)
                step = {**step, "id": f"action_{number:03d}"}
            validate_custom_action(self.station.cell, step)
            if step["id"] in ids:
                raise ConflictError("动作编号已存在")
            self.station.panel.set_meta("custom_actions", [*actions, step])
        return {"step": step}

    def reserve_recipe_id(self, copy_of=None, draft_of=None):
        """在当前工作站预留编号，已删除的模板和放弃的草稿也占用序号。"""
        panel = self.station.panel
        with panel.transaction():
            ids = panel.recipe_ids()
            draft = panel.meta("draft") or {}
            if draft.get("draft"):
                ids.add(draft["draft"]["id"])
            base, suffix = "recipe", "_"
            if copy_of is not None and draft_of is not None:
                raise ValueError("请选择副本或运行草稿编号")
            source = copy_of if copy_of is not None else draft_of
            if source is not None:
                # 另存未同步的本地草稿时，原编号可能还不在模板库中。
                if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", source):
                    raise ValueError("原流程编号无效")
                suffix = "_copy_" if copy_of is not None else "_draft_"
                base = (
                    re.sub(r"_copy_[0-9]{3,}$", "", source)
                    if copy_of is not None
                    else source
                )
                if copy_of is not None and base.startswith("builtin_"):
                    base = "recipe_" + base
            # 长编号只缩短原名称，保留完整的后缀和序号。
            prefix = base[: 80 - len(suffix) - 3] + suffix
            counter = (
                "last_recipe_number"
                if source is None
                else "last_recipe_number:" + prefix
            )
            number = next_number(prefix, ids, panel.meta(counter, 0))
            while True:
                tail = f"{suffix}{number:03d}"
                recipe_id = base[: 80 - len(tail)] + tail
                if recipe_id not in ids:
                    break
                number += 1
            panel.set_meta(counter, number)
        return {"id": recipe_id}

    @staticmethod
    def recipe_catalog(panel):
        """
        合并模拟流程和已保存的流程模板。
        Args:
            panel (Repository): 当前工作站的数据仓库。
        Returns:
            dict: 流程记录列表及导入错误。
        """
        simulations = panel.recipes(simulation=True)
        errors = panel.meta("seed_errors", [])
        saved = [record for record in panel.recipes() if not record.get("deleted_at")]
        return {"records": [*simulations, *saved], "errors": errors}

    def _guard_recipe(self, recipe_id, actor, expected):
        """
        检查操作人、模板标识和版本，防止覆盖并发修改。
        Args:
            recipe_id (str): 流程模板标识。
            actor (str): 执行本次操作的人员姓名。
            expected (int): 客户端所见的当前版本，新建时为 0。
        Returns:
            tuple: 全部模板记录、最新有效记录或 None、下一个版本号。
        """
        if not isinstance(actor, str) or not actor.strip() or len(actor) > 100:
            raise ValueError("Operator name is required")
        if type(expected) is not int or expected < 0:
            raise ValueError("Template expected_version must be a non-negative integer")
        if not isinstance(recipe_id, str) or not recipe_id.strip():
            raise ValueError("流程标识必填")
        if recipe_id.startswith("builtin_"):
            raise ValueError("内置流程请另存为新模板")
        records = self.station.panel.recipes()
        revisions = [
            record for record in records if record["recipe"]["id"] == recipe_id
        ]
        active = [record for record in revisions if not record.get("deleted_at")]
        latest = max(
            active, key=lambda record: record["recipe"]["version"], default=None
        )
        current_version = latest["recipe"]["version"] if latest else 0
        if revisions and not latest:
            raise ConflictError("模板已删除，请另存为新模板")
        if expected != current_version:
            raise ConflictError("模板已更新，请重新加载最新版本，或另存为新模板")
        next_version = (
            max((record["recipe"]["version"] for record in revisions), default=0) + 1
        )
        return records, latest, next_version

    def _append_recipe(self, recipe, actor, operation):
        """
        写入一个新的模板版本并记录操作信息。
        Args:
            recipe (dict): 包含样品板和动作序列的流程模板。
            actor (str): 执行本次操作的人员姓名。
            operation (str): 操作类型，如 save、copy 或 rename。
        Returns:
            dict: 含流程内容和保存信息的版本记录。
        """
        record = {
            "recipe": recipe,
            "builtin": False,
            "actor": actor,
            "saved_at": datetime.now(timezone.utc).isoformat(),
        }
        with self.station.panel.transaction():
            self.station.panel.put_recipe(record)
            self.station.panel.audit(actor, operation, record)
        return record

    def save_recipe(self, payload, preview=None):
        """
        校验模板版本和预演结果后保存新版本或副本。
        Args:
            payload (dict): 模板定义、操作人、预期版本及保存方式。
            preview (PreviewPlan 或 None): 已执行的预演计划，尚未完成预演时为空，默认为 None。
        Returns:
            dict 或 PreviewPlan: 已保存的模板记录或写入前需执行的预演计划。
        """
        recipe = copy.deepcopy(payload.get("recipe"))
        if not isinstance(recipe, dict):
            raise ValueError("流程配置必填")
        actor = payload.get("actor")
        _, _, version = self._guard_recipe(
            recipe.get("id"), actor, payload.get("expected_version")
        )
        recipe["version"] = version
        available = self.station.available_cell()
        if preview is None:
            return PreviewPlan(available, recipe)
        preview.checked_workflow(available, recipe)
        return self._append_recipe(
            recipe, actor, "copy" if payload.get("operation") == "copy" else "save"
        )

    def rename_recipe(self, payload):
        """
        基于最新有效模板创建改名后的版本。
        Args:
            payload (dict): 模板标识、新名称、操作人及预期版本。
        Returns:
            dict: 保留原流程内容的新版本记录。
        """
        actor = payload.get("actor")
        name = payload.get("name")
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 100:
            raise ValueError("请填写流程名称（最多 100 字）")
        _, latest, version = self._guard_recipe(
            payload.get("recipe_id"), actor, payload.get("expected_version")
        )
        if not latest:
            raise ConflictError("未找到已保存模板")
        recipe = {**latest["recipe"], "name": name.strip(), "version": version}
        return self._append_recipe(recipe, actor, "rename")

    def delete_recipe(self, payload):
        """
        按选定范围将模板版本标记为已删除。
        Args:
            payload (dict): 模板标识、所选版本、删除范围、操作人及预期版本。
        Returns:
            dict: 模板标识和已删除的版本号列表。
        """
        recipe_id, actor = payload.get("recipe_id"), payload.get("actor")
        version, scope = payload.get("version"), payload.get("scope")
        if (
            type(version) is not int
            or version < 1
            or scope not in ("version", "template")
        ):
            raise ValueError("请选择要删除的模板版本和范围")
        records, _, _ = self._guard_recipe(
            recipe_id, actor, payload.get("expected_version")
        )
        active = [
            record
            for record in records
            if record["recipe"]["id"] == recipe_id and not record.get("deleted_at")
        ]
        if not any(record["recipe"]["version"] == version for record in active):
            raise ConflictError("所选模板版本已删除，请重新选择")
        deleted = (
            {record["recipe"]["version"] for record in active}
            if scope == "template"
            else {version}
        )
        stamp = datetime.now(timezone.utc).isoformat()
        with self.station.panel.transaction():
            for record in active:
                if record["recipe"]["version"] in deleted:
                    record.update(deleted_at=stamp, deleted_by=actor)
                    self.station.panel.put_recipe(record)
            self.station.panel.audit(actor, "delete", payload)
        return {"recipe_id": recipe_id, "deleted_versions": sorted(deleted)}
