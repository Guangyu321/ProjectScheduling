"""Explicit device plugins and durable per-command device routing."""

from functools import partial
from pathlib import Path
from typing import Protocol, runtime_checkable
import copy
import hashlib
from ..bindings import open_routes, open_device_ledger
from .driver.adapter import DriverAdapter
from ..core.serialization import digest


@runtime_checkable
class DeviceDriver(Protocol):
    """Implement this boundary for one device; constructors own connection setup.

    submit acknowledges acceptance, query returns physical evidence. Implementations
    must not retry unknown physical actions or advance workflow steps themselves.
    """

    def describe(self) -> dict:
        """
        声明驱动应提供的设备能力描述接口。
        Args:
            无。
        Returns:
            dict: 驱动名称、支持的功能和限制。
        """
        ...

    def health(self) -> dict:
        """
        声明驱动应提供的健康状态查询接口。
        Args:
            无。
        Returns:
            dict: 设备在线状态及相关诊断信息。
        """
        ...

    def submit(self, command_id: str, step: dict, now: float) -> dict:
        """
        声明驱动接收命令的接口，完成结果由查询接口确认。
        Args:
            command_id (str): 用于跟踪同一次执行的命令标识。
            step (dict): 包含设备、样品板和动作参数的步骤定义。
            now (float): 当前虚拟时间，单位为秒。
        Returns:
            dict: 命令的受理状态。
        """
        ...

    def query(self, command_id: str, now: float) -> dict:
        """
        声明按原命令标识查询执行结果的接口。
        Args:
            command_id (str): 用于跟踪同一次执行的命令标识。
            now (float): 当前虚拟时间，单位为秒。
        Returns:
            dict: 命令状态为 running、succeeded 或 unknown，成功时附带结束时间和结果。
        """
        ...

    def close(self) -> None:
        """
        声明释放驱动连接和相关资源的接口。
        Args:
            无。
        Returns:
            None: 无返回值。
        """
        ...


class DriverRegistry:
    def __init__(self):
        """
        初始化空的驱动工厂注册表。
        Args:
            无。
        Returns:
            None: 无返回值。
        """
        self._factories = {}

    def register(self, key, factory):
        """
        显式注册唯一的驱动工厂，避免按用户输入动态导入模块。
        Args:
            key (str): 非空且尚未注册的驱动键。
            factory (Callable): 接收设备配置和状态路径的驱动工厂。
        Returns:
            None: 无返回值。
        """
        if (
            not isinstance(key, str)
            or not key.strip()
            or key in self._factories
            or not callable(factory)
        ):
            raise ValueError("Driver key must be unique and factory must be callable")
        self._factories[key] = factory

    def register_managed(self, key, factory, *, policy=None):
        """
        注册由独立线程维护心跳并限制调用时长的 SDK 驱动工厂。
        Args:
            key (str): 唯一驱动注册键。
            factory (Callable): 接收设备配置及状态路径并返回驱动实例的工厂。
            policy (LinkPolicy 或 None): 心跳、调用超时与重连策略，缺省时使用默认策略，默认为 None。
        Returns:
            None: 无返回值。
        """
        from .managed import LinkPolicy, ManagedDriver

        if not callable(factory):
            raise ValueError("Driver factory must be callable")
        policy = LinkPolicy() if policy is None else policy
        if not isinstance(policy, LinkPolicy):
            raise ValueError("Invalid link policy")
        self.register(
            key, lambda config, path: ManagedDriver(factory, config, path, policy)
        )

    def create(self, key, config, path):
        """
        使用已注册的工厂创建驱动并检查其是否符合设备协议。
        Args:
            key (str): 已注册的驱动键。
            config (dict): 含设备标识、类型和能力列表的配置。
            path (str 或 Path): 用于区分数据库记录范围的逻辑路径。
        Returns:
            DeviceDriver: 通过接口检查的驱动实例。
        """
        if key not in self._factories:
            raise ValueError(f"Driver is not registered: {key}")
        driver = self._factories[key](copy.deepcopy(config), Path(path))
        if not isinstance(driver, DeviceDriver):
            if hasattr(driver, "close"):
                driver.close()
            raise ValueError(f"Driver {key} does not implement DeviceDriver")
        return driver

    def keys(self):
        """
        按名称列出已注册的驱动。
        Args:
            无。
        Returns:
            list: 排序后的驱动键列表。
        """
        return sorted(self._factories)


def default_registry(*, ledger_factory=open_device_ledger):
    """
    创建包含模拟驱动适配器的默认注册表。
    Args:
        ledger_factory (Callable): 按设备路径创建独立命令账本，默认为 open_device_ledger。
    Returns:
        DriverRegistry: 已注册 simulated 工厂的实例。
    """
    registry = DriverRegistry()
    registry.register(
        "simulated", partial(DriverAdapter, ledger_factory=ledger_factory)
    )
    return registry


class DeviceRouter:
    """Persist routing before sending so a restart queries the original device."""

    def __init__(
        self, workcell, state_dir, registry, faults=None, *, route_factory=open_routes
    ):
        """
        打开命令路由表并为工作站中的每台设备创建独立驱动。
        Args:
            workcell (dict): 工作站的设备、板位、资源和转运配置。
            state_dir (str 或 Path): 路由表和各设备账本共用的逻辑根目录。
            registry (DriverRegistry): 按驱动键创建实例的注册表。
            faults (dict 或 None): 步骤标识到 lost_ack 或 unknown 的映射，省略时不注入故障，默认为 None。
            route_factory (Callable): 按逻辑路径创建路由账本，实例关闭时释放，默认为 open_routes。
        Returns:
            None: 无返回值。
        """
        directory = Path(state_dir).resolve()
        self.path = directory / "routes"
        self.drivers = {}
        self.config = copy.deepcopy(workcell)
        self.routes = None
        try:
            self.routes = route_factory(self.path)
            for config in self.config["devices"]:
                key = config["id"]
                if key in self.drivers:
                    raise ValueError("Duplicate device id")
                config = dict(config, faults=faults or {})
                device_scope = hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]
                self.drivers[key] = registry.create(
                    config["driver"], config, directory / device_scope
                )
        except BaseException:
            self.close()
            raise

    def describe(self):
        """
        列出各台设备绑定的驱动及其能力。
        Args:
            无。
        Returns:
            list: 设备标识、驱动键、能力和驱动特性组成的记录列表。
        """
        return [
            {
                "device_id": d["id"],
                "driver": d["driver"],
                "capabilities": d["capabilities"],
                "features": self.drivers[d["id"]].describe(),
            }
            for d in self.config["devices"]
        ]

    def health(self):
        """
        汇总工作站中各驱动的健康状态。
        Args:
            无。
        Returns:
            dict: 以设备标识为键的健康信息。
        """
        return {key: driver.health() for key, driver in self.drivers.items()}

    def submit(self, command_id, step, now):
        """
        先保存命令与设备的对应关系，再将步骤提交给目标驱动。
        Args:
            command_id (str): 用于跟踪同一次执行的命令标识。
            step (dict): 包含设备、样品板和动作参数的步骤定义。
            now (float): 当前虚拟时间，单位为秒。
        Returns:
            dict: 目标设备驱动返回的命令受理或执行状态。
        """
        device_id = step["device_id"]
        if device_id not in self.drivers:
            raise ValueError("Unregistered device")
        self.routes.bind(command_id, device_id, digest(step))
        return self.drivers[device_id].submit(command_id, step, now)

    def query(self, command_id, now):
        """
        根据持久化路由向原设备查询命令，缺少路由时返回未知状态。
        Args:
            command_id (str): 用于跟踪同一次执行的命令标识。
            now (float): 当前虚拟时间，单位为秒。
        Returns:
            dict: 命令状态为 running、succeeded 或 unknown，成功时附带结束时间和结果。
        """
        device_id = self.routes.lookup(command_id)
        if device_id is None:
            return {"state": "unknown"}
        return self.drivers[device_id].query(command_id, now)

    def execution_count(self):
        """
        统计所有设备驱动记录的执行次数。
        Args:
            无。
        Returns:
            int: 各驱动执行计数之和。
        """
        return sum(driver.execution_count() for driver in self.drivers.values())

    def close(self):
        """
        关闭各设备驱动并释放路由表连接。
        Args:
            无。
        Returns:
            None: 无返回值。
        """
        for driver in self.drivers.values():
            driver.close()
        self.drivers = {}
        if self.routes is not None:
            self.routes.close()
            self.routes = None
