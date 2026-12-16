"""ScannerDriver: edit the named action methods to customize this device's simulation."""

from ..driver_base import DriverBase
from .simulation import ScannerSimulation


class ScannerDriver(ScannerSimulation, DriverBase):
    actions = {"identity.scan": "scan"}

    def scan(self, params):
        """
        调用扫码器的模拟方法读取条码。
        Args:
            params (dict): 含动作参数 step.parameters 和输入数据 input_data 的模拟任务。
        Returns:
            dict: 识别到的条码和附带该条码的输出数据。
        """
        return self.simulate_scan(params)
