"""StackDriver: edit the named action methods to customize this device's simulation."""

from ..driver_base import DriverBase
from .simulation import StackSimulation


class StackDriver(StackSimulation, DriverBase):
    actions = {"stack.present": "present"}

    def present(self, params):
        """
        调用耗材堆栈的模拟方法供板。
        Args:
            params (dict): 含动作参数 step.parameters 和输入数据 input_data 的模拟任务。
        Returns:
            dict: 供板参数及标记为已供板的数据。
        """
        return self.simulate_present(params)
