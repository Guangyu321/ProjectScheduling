"""RobotDriver: edit the named action methods to customize this device's simulation."""

from ..driver_base import DriverBase
from .simulation import RobotSimulation


class RobotDriver(RobotSimulation, DriverBase):
    actions = {"plate.transport": "transport"}

    def transport(self, params):
        """
        调用机械臂的模拟方法将样品板转运到目标板位。
        Args:
            params (dict): 含 step.target 目标板位和 input_data 输入数据的任务。
        Returns:
            dict: 确认的目标位置和转运后的样品板数据。
        """
        return self.simulate_transport(params)
