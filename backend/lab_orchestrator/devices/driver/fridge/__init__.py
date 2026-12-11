"""FridgeDriver: edit the named action methods to customize this device's simulation."""

from ..driver_base import DriverBase
from .simulation import FridgeSimulation


class FridgeDriver(FridgeSimulation, DriverBase):
    actions = {"storage.store": "store", "storage.retrieve": "retrieve"}

    def store(self, params):
        """Simulate storage.store; parameters are in params['step']['parameters']."""
        return self.simulate_store(params)

    def retrieve(self, params):
        """Simulate storage.retrieve; parameters are in params['step']['parameters']."""
        return self.simulate_retrieve(params)
