"""ScannerDriver: edit the named action methods to customize this device's simulation."""

from ..driver_base import DriverBase
from .simulation import ScannerSimulation


class ScannerDriver(ScannerSimulation, DriverBase):
    actions = {"identity.scan": "scan"}

    def scan(self, params):
        """Simulate identity.scan; parameters are in params['step']['parameters']."""
        return self.simulate_scan(params)
