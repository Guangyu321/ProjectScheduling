"""Default factories for callers that do not supply their own device ledgers."""


def open_routes(path):
    """
    按逻辑路径创建用于保存命令去向的路由账本。
    Args:
        path (str 或 Path): 区分账本数据范围的逻辑路径。
    Returns:
        RouteLedger: 已打开的命令路由账本。
    """
    from .persistence.device_ledgers import RouteLedger

    return RouteLedger(path)


def open_device_ledger(path):
    """
    按逻辑路径创建设备命令与动作账本。
    Args:
        path (str 或 Path): 区分账本数据范围的逻辑路径。
    Returns:
        DeviceLedger: 已打开的设备执行账本。
    """
    from .persistence.device_ledgers import DeviceLedger

    return DeviceLedger(path)
