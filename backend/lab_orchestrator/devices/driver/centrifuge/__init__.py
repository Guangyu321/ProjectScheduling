"""CentrifugeDriver: edit the named action methods to customize this device's simulation."""

from ..driver_base import DriverBase
from .simulation import CentrifugeSimulation


class CentrifugeDriver(CentrifugeSimulation, DriverBase):
    actions = {"plate.centrifuge": "centrifuge"}

    def centrifuge(self, params):
        """Simulate plate.centrifuge; parameters are in params['step']['parameters']."""
        return self.simulate_centrifuge(params)
