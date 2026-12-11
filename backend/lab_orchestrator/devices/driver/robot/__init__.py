"""RobotDriver: edit the named action methods to customize this device's simulation."""

from ..driver_base import DriverBase
from .simulation import RobotSimulation


class RobotDriver(RobotSimulation, DriverBase):
    actions = {"plate.transport": "transport"}

    def transport(self, params):
        """Simulate plate.transport; parameters are in params['step']['parameters']."""
        return self.simulate_transport(params)
