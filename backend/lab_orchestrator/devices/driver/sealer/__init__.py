"""SealerDriver: edit the named action methods to customize this device's simulation."""

from ..driver_base import DriverBase
from .simulation import SealerSimulation


class SealerDriver(SealerSimulation, DriverBase):
    actions = {"plate.seal": "seal"}

    def seal(self, params):
        """Simulate plate.seal; parameters are in params['step']['parameters']."""
        return self.simulate_seal(params)
