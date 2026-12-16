"""FluorometerDriver: edit the named action methods to customize this device's simulation."""

from ..driver_base import DriverBase
from .simulation import FluorometerSimulation


class FluorometerDriver(FluorometerSimulation, DriverBase):
    actions = {"fluorescence.measure": "measure"}

    def measure(self, params):
        """
        调用荧光检测仪的模拟方法读取样品。
        Args:
            params (dict): 含动作参数 step.parameters 和输入数据 input_data 的模拟任务。
        Returns:
            dict: 荧光读数、单位、方法标识及更新后的样品数据。
        """
        return self.simulate_measure(params)
