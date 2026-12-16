"""LiquidHandlerDriver: edit the named action methods to customize this device's simulation."""

from ..driver_base import DriverBase
from .simulation import LiquidHandlerSimulation


class LiquidHandlerDriver(LiquidHandlerSimulation, DriverBase):
    actions = {"liquid.transfer": "transfer"}

    def transfer(self, params):
        """
        调用移液站的模拟方法执行液体转移。
        Args:
            params (dict): 含动作参数 step.parameters 和输入数据 input_data 的模拟任务。
        Returns:
            dict: 移液动作参数和记录了移液方法的数据。
        """
        return self.simulate_transfer(params)
