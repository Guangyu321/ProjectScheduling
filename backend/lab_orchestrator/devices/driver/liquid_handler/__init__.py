"""LiquidHandlerDriver: edit the named action methods to customize this device's simulation."""

from ..driver_base import DriverBase
from .simulation import LiquidHandlerSimulation


class LiquidHandlerDriver(LiquidHandlerSimulation, DriverBase):
    actions = {"liquid.transfer": "transfer"}

    def transfer(self, params):
        """Simulate liquid.transfer; parameters are in params['step']['parameters']."""
        return self.simulate_transfer(params)
