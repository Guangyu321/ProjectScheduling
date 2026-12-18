"""Editor defaults and station draft persistence."""

from uuid import uuid4

from ..station import Station


class DraftService:
    def __init__(self, station: Station):
        """
        初始化当前工作站的草稿服务。
        Args:
            station (Station): 控制线程持有的工作站及其当前批次。
        Returns:
            None: 无返回值。
        """
        self.station = station

    @staticmethod
    def starter_recipe(panel, cell, flow):
        """
        选取已保存的首个模拟流程作为初稿，没有时构造空白串行流程。
        Args:
            panel (Repository): 当前工作站的数据仓库。
            cell (dict): 工作站的设备、板位、资源和转运配置。
            flow (dict 或 None): 用于提取初始样品板的默认工作流，新站点可为空。
        Returns:
            dict: 用于初始化编辑器的流程定义。
        """
        simulations = panel.recipes(simulation=True)
        if simulations:
            return simulations[0]["recipe"]
        locations = {slot["id"] for slot in cell["locations"]}
        return {
            "id": "recipe_" + uuid4().hex[:12],
            "name": "新流程",
            "version": 1,
            "execution_mode": "serial",
            "plates": [
                plate
                for plate in (flow or {}).get("plates", [])
                if {plate["initial_location"], plate["final_location"]} <= locations
            ],
            "operations": [],
        }

    def save(self, payload):
        """
        校验并保存工作站的流程编辑草稿。
        Args:
            payload (dict): 操作人、草稿操作及编辑器数据。
        Returns:
            dict: 保存成功时包含值为 True 的 saved 字段。
        """
        actor, op, data = (
            payload.get("actor"),
            payload.get("operation"),
            payload.get("data"),
        )
        if not isinstance(actor, str) or not 1 <= len(actor.strip()) <= 100:
            raise ValueError("请填写操作人")
        if op not in (
            "edit",
            "new",
            "load",
            "import",
            "export",
            "clear",
            "save",
            "copy",
        ):
            raise ValueError("草稿操作无效")
        draft = data.get("draft") if isinstance(data, dict) else None
        if (
            not isinstance(draft, dict)
            or not isinstance(draft.get("id"), str)
            or not isinstance(draft.get("name"), str)
            or not isinstance(draft.get("operations"), list)
            or not isinstance(draft.get("plates"), list)
            or any(
                not isinstance(item, dict) or not isinstance(item.get("id"), str)
                for item in draft["operations"] + draft["plates"]
            )
            or type(data.get("baseVersion")) is not int
            or type(data.get("dirty")) is not bool
        ):
            raise ValueError("草稿格式无效")
        with self.station.panel.transaction():
            self.station.panel.set_meta("draft", data)
            if op != "edit":
                self.station.panel.audit(actor, op, data)
        return {"saved": True}
