"""StackDriver: edit the named action methods to customize this device's simulation."""

from ..driver_base import DriverBase
from .simulation import StackSimulation


class StackDriver(StackSimulation, DriverBase):
    actions = {"stack.present": "present"}

    def present(self, params):
        """Simulate stack.present; parameters are in params['step']['parameters']."""
        return self.simulate_present(params)
