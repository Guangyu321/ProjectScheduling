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
    """
    按配置中的设备类型创建独立驱动实例。
    Args:
        config (dict): 含设备标识、类型和能力列表的配置。
        refresh_data_cb (Callable 或 None): 接收设备名称和新状态的回调，默认为 None。
    Returns:
        DriverBase: 对应设备类型的驱动实例，需另行初始化。
    """
    kind = config.get("kind")
    if kind not in DEVICE_TYPES:
        raise ValueError(f"Unknown device kind: {kind}")
    return DEVICE_TYPES[kind](config, refresh_data_cb=refresh_data_cb)


def create_device_for_step(step):
    """
    为缺少工作站配置的旧版模拟器按步骤能力匹配唯一设备类型。
    Args:
        step (dict): 包含设备、样品板和动作参数的步骤定义。
    Returns:
        DriverBase: 使用步骤设备标识和匹配类型创建的模拟设备。
    """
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
