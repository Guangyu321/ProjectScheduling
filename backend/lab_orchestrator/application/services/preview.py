"""Detached input for the simulation pool. No station or writer handles cross threads."""

from copy import deepcopy
import math
from pathlib import Path
from uuid import uuid4

from ...execution.controls import ConflictError
from ...execution.engine import Engine
from ...devices.drivers import DeviceRouter, default_registry
from ...persistence.database import preview_tables
from ...workflows.recipes import compile_recipe
from ...workflows.validation import require, require_available_route


def preview_recipe(cell, recipe):
    """
    使用隔离的临时表和无故障模拟设备预演实际调度过程。
    Args:
        cell (dict): 工作站的设备、板位、资源和转运配置。
        recipe (dict): 包含样品板和动作序列的流程模板。
    Returns:
        dict: 编译后的工作流、模拟时间线和统计摘要。
    """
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
                commands = engine.timeline_commands()
                if engine.run_state() == "succeeded":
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
            try:
                if engine is not None:
                    engine.close()
            finally:
                simulator.close()


class PreviewPlan:
    def __init__(self, cell, recipe):
        """
        保存独立的工作站和模板数据供后续预演。
        Args:
            cell (dict): 工作站的设备、板位、资源和转运配置。
            recipe (dict): 包含样品板和动作序列的流程模板。
        Returns:
            None: 无返回值。
        """
        self.cell = deepcopy(cell)
        self.recipe = deepcopy(recipe)

    def run(self):
        """
        执行流程预演并缓存报告供提交阶段复核。
        Args:
            无。
        Returns:
            dict: 工作流、模拟时间线和预演统计。
        """
        self.report = preview_recipe(self.cell, self.recipe)
        return self.report

    def checked_workflow(self, cell, recipe):
        """
        复核工作站及模板与预演时的输入是否一致。
        Args:
            cell (dict): 工作站的设备、板位、资源和转运配置。
            recipe (dict): 包含样品板和动作序列的流程模板。
        Returns:
            dict: 通过一致性检查的已编译工作流。
        """
        if cell != self.cell or recipe != self.recipe:
            raise ConflictError(
                "预演期间设备配置、可用状态或流程版本发生变化，请重新提交"
            )
        return self.report["workflow"]
