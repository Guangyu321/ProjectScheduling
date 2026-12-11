"""PeelerDriver: edit the named action methods to customize this device's simulation."""

from ..driver_base import DriverBase
from .simulation import PeelerSimulation


class PeelerDriver(PeelerSimulation, DriverBase):
    actions = {"plate.peel": "peel"}

    def peel(self, params):
        """Simulate plate.peel; parameters are in params['step']['parameters']."""
        return self.simulate_peel(params)
