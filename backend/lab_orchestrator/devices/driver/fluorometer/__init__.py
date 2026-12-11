"""FluorometerDriver: edit the named action methods to customize this device's simulation."""

from ..driver_base import DriverBase
from .simulation import FluorometerSimulation


class FluorometerDriver(FluorometerSimulation, DriverBase):
    actions = {"fluorescence.measure": "measure"}

    def measure(self, params):
        """Simulate fluorescence.measure; parameters are in params['step']['parameters']."""
        return self.simulate_measure(params)
