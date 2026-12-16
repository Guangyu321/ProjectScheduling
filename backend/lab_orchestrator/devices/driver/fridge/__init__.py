"""FridgeDriver: edit the named action methods to customize this device's simulation."""

from ..driver_base import DriverBase
from .simulation import FridgeSimulation


class FridgeDriver(FridgeSimulation, DriverBase):
    actions = {"storage.store": "store", "storage.retrieve": "retrieve"}

    def store(self, params):
        """
        调用冷藏设备的模拟方法将样品板入库。
        Args:
            params (dict): 含动作参数 step.parameters 和输入数据 input_data 的模拟任务。
        Returns:
            dict: 入库动作参数及标记为已存放的数据。
        """
        return self.simulate_store(params)

    def retrieve(self, params):
        """
        调用冷藏设备的模拟方法将样品板出库。
        Args:
            params (dict): 含动作参数 step.parameters 和输入数据 input_data 的模拟任务。
        Returns:
            dict: 出库动作参数及标记为已取出的数据。
        """
        return self.simulate_retrieve(params)
