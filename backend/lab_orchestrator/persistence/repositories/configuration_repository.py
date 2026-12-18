import json

from ..models import Device
from ..storage import Store, encode


class ConfigurationRepository(Store):
    def configuration(self):
        """
        读取工作站拓扑并组装设备配置。
        Args:
            无。
        Returns:
            dict 或 None: 已保存的工作站配置，尚未配置时为 None。
        """
        cell = self.meta("topology")
        if cell is not None:
            cell["devices"] = [
                json.loads(row[0])
                for row in self.db.rows(
                    Device, columns=(Device.body,), order_by=(Device.ordinal,)
                )
            ]
        return cell

    def save_configuration(self, cell):
        """
        保存工作站拓扑和设备配置。
        Args:
            cell (dict): 工作站的设备、板位、资源和转运配置。
        Returns:
            None: 无返回值。
        """
        self.set_meta("topology", {k: v for k, v in cell.items() if k != "devices"})
        self.db.remove(Device)
        self.db.add_many(
            Device,
            [
                dict(id=d["id"], ordinal=index, body=encode(d))
                for index, d in enumerate(cell["devices"])
            ],
        )
