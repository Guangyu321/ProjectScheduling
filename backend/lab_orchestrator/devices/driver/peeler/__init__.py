"""PeelerDriver: edit the named action methods to customize this device's simulation."""

from ..driver_base import DriverBase
from .simulation import PeelerSimulation


class PeelerDriver(PeelerSimulation, DriverBase):
    actions = {"plate.peel": "peel"}

    def peel(self, params):
        """
        调用撕膜机的模拟方法移除样品板封膜。
        Args:
            params (dict): 含动作参数 step.parameters 和输入数据 input_data 的模拟任务。
        Returns:
            dict: 撕膜参数和已解除密封的样品板数据。
        """
        return self.simulate_peel(params)
