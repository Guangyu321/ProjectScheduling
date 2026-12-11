"""ShakerDriver: edit the named action methods to customize this device's simulation."""

from ..driver_base import DriverBase
from .simulation import ShakerSimulation


class ShakerDriver(ShakerSimulation, DriverBase):
    actions = {"plate.shake": "shake"}

    def shake(self, params):
        """Simulate plate.shake; parameters are in params['step']['parameters']."""
        return self.simulate_shake(params)
