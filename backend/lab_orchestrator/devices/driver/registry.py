"""Explicit device kinds; no imports derived from user-supplied strings."""

from .driver_base import DriverBase
from .robot import RobotDriver
from .liquid_handler import LiquidHandlerDriver
from .sealer import SealerDriver
from .peeler import PeelerDriver
from .shaker import ShakerDriver
from .fridge import FridgeDriver
from .stack import StackDriver
from .fluorometer import FluorometerDriver
from .centrifuge import CentrifugeDriver
from .scanner import ScannerDriver

DEVICE_TYPES = {
    "robot": RobotDriver,
    "liquid_handler": LiquidHandlerDriver,
    "sealer": SealerDriver,
    "peeler": PeelerDriver,
    "shaker": ShakerDriver,
    "fridge": FridgeDriver,
    "stack": StackDriver,
    "fluorometer": FluorometerDriver,
    "centrifuge": CentrifugeDriver,
    "scanner": ScannerDriver,
    "custom": DriverBase,
}


def create_device(config, refresh_data_cb=None):
    kind = config.get("kind")
    if kind not in DEVICE_TYPES:
        raise ValueError(f"Unknown device kind: {kind}")
    return DEVICE_TYPES[kind](config, refresh_data_cb=refresh_data_cb)


def create_device_for_step(step):
    """Resolve the old Simulator API, which has steps but no workcell config."""
    matches = [
        (kind, cls)
        for kind, cls in DEVICE_TYPES.items()
        if step["capability"] in cls.actions
    ]
    if len(matches) != 1:
        raise ValueError(
            "Legacy simulation requires one registered device kind for this capability"
        )
    kind, cls = matches[0]
    return create_device(
        {"id": step["device_id"], "kind": kind, "capabilities": list(cls.actions)}
    )
