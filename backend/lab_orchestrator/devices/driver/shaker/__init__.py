"""ShakerDriver: edit the named action methods to customize this device's simulation."""

from ..driver_base import DriverBase
from .simulation import ShakerSimulation


class ShakerDriver(ShakerSimulation, DriverBase):
    actions = {"plate.shake": "shake"}

    def shake(self, params):
        """
        调用振荡器的模拟方法处理样品板。
        Args:
            params (dict): 含动作参数 step.parameters 和输入数据 input_data 的模拟任务。
        Returns:
            dict: 振荡参数和记录了振荡方法的数据。
        """
        return self.simulate_shake(params)
