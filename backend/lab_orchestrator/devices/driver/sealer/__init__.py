"""SealerDriver: edit the named action methods to customize this device's simulation."""

from ..driver_base import DriverBase
from .simulation import SealerSimulation


class SealerDriver(SealerSimulation, DriverBase):
    actions = {"plate.seal": "seal"}

    def seal(self, params):
        """
        调用封膜机的模拟方法密封样品板。
        Args:
            params (dict): 含动作参数 step.parameters 和输入数据 input_data 的模拟任务。
        Returns:
            dict: 封膜参数和已密封的样品板数据。
        """
        return self.simulate_seal(params)
