"""CentrifugeDriver: edit the named action methods to customize this device's simulation."""

from ..driver_base import DriverBase
from .simulation import CentrifugeSimulation


class CentrifugeDriver(CentrifugeSimulation, DriverBase):
    actions = {"plate.centrifuge": "centrifuge"}

    def centrifuge(self, params):
        """
        调用离心机的模拟方法执行离心动作。
        Args:
            params (dict): 含动作参数 step.parameters 和输入数据 input_data 的模拟任务。
        Returns:
            dict: 离心参数及记录了离心方法的数据。
        """
        return self.simulate_centrifuge(params)
