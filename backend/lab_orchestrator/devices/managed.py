"""Single-owner communication for explicitly registered hardware drivers.

A connection is never used concurrently. A timeout quarantines it until the
outstanding call returns. Only connection setup and heartbeat are retried.
"""

from concurrent.futures import Future
from copy import deepcopy
from dataclasses import dataclass
import math
from queue import Empty, Queue
from threading import Event, Lock, Thread
from time import monotonic


@dataclass(frozen=True)
class LinkPolicy:
    timeout: float = 3
    heartbeat: float = 5
    reconnect_min: float = 1
    reconnect_max: float = 30

    def __post_init__(self):
        """
        检查通信时间是否在 0 到 86400 秒之间且大于零，并核对重连间隔上下限。
        Args:
            无。
        Returns:
            None: 无返回值。
        """
        for value in vars(self).values():
            if (
                type(value) not in (int, float)
                or not math.isfinite(value)
                or not 0 < value <= 86400
            ):
                raise ValueError("通信时间参数必须在 (0, 86400] 秒内")
        if self.reconnect_min > self.reconnect_max:
            raise ValueError("重连间隔配置无效")


class ManagedDriver:
    """Wrap one DeviceDriver factory. All SDK calls belong to one daemon thread."""

    def __init__(self, factory, config, path, policy=LinkPolicy()):
        """
        启动独占设备连接的线程，在策略规定的期限内等待首次连接。
        Args:
            factory (Callable): 接收设备配置及状态路径并返回驱动实例的工厂。
            config (dict): 包含设备标识和驱动参数的配置。
            path (str 或 Path): 区分账本数据范围的逻辑路径。
            policy (LinkPolicy): 调用超时、心跳周期和重连间隔配置，默认为 LinkPolicy()。
        Returns:
            None: 无返回值。
        """
        self.policy = policy
        self._factory = lambda: factory(deepcopy(config), path)
        self._lock = Lock()
        self._stop = Event()
        self._ready = Event()
        self._jobs = Queue()
        self._health = {"online": False, "status": "connecting"}
        self._features = {}
        self._last = None
        self._active = None
        self._pending = None
        self._uncertain = False
        self._seen = set()
        self._worker = Thread(
            target=self._loop, daemon=True, name="device-" + config["id"]
        )
        self._worker.start()
        if not self._ready.wait(policy.timeout):
            with self._lock:
                if not self._ready.is_set():
                    self._offline("connect_timeout")

    def describe(self):
        """
        复制最近一次连接成功时读取的驱动能力。
        Args:
            无。
        Returns:
            dict: 缓存的设备特性副本，未获取时为空字典。
        """
        with self._lock:
            return deepcopy(self._features)

    def health(self):
        """
        结合心跳时效、待核实命令和关闭状态生成设备健康信息。
        Args:
            无。
        Returns:
            dict: 在线状态、心跳距今秒数以及适用时的待核实命令标识。
        """
        with self._lock:
            health = deepcopy(self._health)
            age = monotonic() - self._last if self._last is not None else None
            if age is not None and age > self.policy.heartbeat + self.policy.timeout:
                health.update(online=False, status="heartbeat_timeout")
            if self._pending is not None:
                health["pending_command"] = self._pending
                if health.get("online"):
                    health["status"] = "fault" if self._uncertain else "busy"
            if self._stop.is_set():
                health.update(online=False, status="offline")
            return dict(health, heartbeat_age_s=age)

    def _offline(self, reason):
        """
        记录设备离线原因，将尚未确认的命令标记为结果不确定。
        Args:
            reason (str): 连接异常、超时或主动关闭的原因。
        Returns:
            None: 无返回值。
        """
        self._health = {"online": False, "status": "offline", "reason": reason}
        if self._pending is not None:
            self._uncertain = True

    def _probe(self, driver, started):
        """
        在通信时限内检查驱动在线状态，成功后刷新健康信息和心跳时间。
        Args:
            driver (DeviceDriver): 当前线程持有的设备驱动。
            started (float): 本次连接或探测开始时的单调时钟秒数。
        Returns:
            None: 无返回值。
        """
        result = driver.health()
        if (
            not isinstance(result, dict)
            or result.get("online") is not True
            or monotonic() - started > self.policy.timeout
        ):
            raise ConnectionError("heartbeat failed")
        with self._lock:
            self._health = deepcopy(result)
            self._last = monotonic()

    def _loop(self):
        """
        串行执行心跳和命令调用，连接异常时按退避间隔重连，避免重发设备动作。
        Args:
            无。
        Returns:
            None: 无返回值。
        """
        delay = self.policy.reconnect_min
        while not self._stop.is_set():
            driver = None
            try:
                started = monotonic()
                driver = self._factory()
                features = driver.describe()
                with self._lock:
                    self._features = deepcopy(features)
                self._probe(driver, started)
                self._ready.set()
                while not self._stop.is_set():
                    remaining = self._last + self.policy.heartbeat - monotonic()
                    if remaining <= 0:
                        self._probe(driver, monotonic())
                        delay = self.policy.reconnect_min
                        continue
                    try:
                        job = self._jobs.get(timeout=remaining)
                    except Empty:
                        continue
                    if job is None:
                        return
                    future, action, args, deadline = job
                    with self._lock:
                        if (
                            future.done()
                            or self._stop.is_set()
                            or monotonic() >= deadline
                        ):
                            raise TimeoutError("调用已过期")
                    result = deepcopy(getattr(driver, action)(*args))
                    with self._lock:
                        if future.done() or monotonic() >= deadline:
                            raise TimeoutError("设备响应超时")
                        if args[0] == self._pending:
                            state = (
                                result.get("state")
                                if isinstance(result, dict)
                                else None
                            )
                            self._uncertain = state not in ("running", "accepted")
                            if action == "query" and state in (
                                "succeeded",
                                "not_started",
                            ):
                                self._pending = None
                        self._active = None
                        future.set_result(result)
            except Exception as exc:
                with self._lock:
                    self._offline(type(exc).__name__)
                    if self._active is not None and not self._active.done():
                        self._active.set_exception(exc)
                    self._active = None
                    while not self._jobs.empty():
                        self._jobs.get_nowait()
                self._ready.set()
            finally:
                if driver is not None:
                    try:
                        driver.close()
                    except Exception:
                        # A failed teardown cannot be assumed to release exclusive access.
                        with self._lock:
                            self._offline("close_failed")
                        self._stop.set()
            self._stop.wait(delay)
            delay = min(self.policy.reconnect_max, delay * 2)

    def _call(self, action, *args):
        """
        检查连接和待核实命令并限时调用驱动，超时后隔离迟到的响应。
        Args:
            action (str): 驱动方法名 submit 或 query。
            *args (tuple): 首项为命令标识的驱动调用参数。
        Returns:
            dict: 底层驱动返回的受理状态或查询结果。
        """
        args = deepcopy(args)
        future = Future()
        deadline = monotonic() + self.policy.timeout
        with self._lock:
            if (
                self._stop.is_set()
                or not self._health.get("online")
                or monotonic() - self._last
                > self.policy.heartbeat + self.policy.timeout
            ):
                raise ConnectionError("设备未连接或心跳已过期")
            if self._active is not None:
                raise RuntimeError("设备通信尚未完成")
            if action == "submit":
                if self._pending is not None or args[0] in self._seen:
                    raise RuntimeError("命令已提交或上次操作待核实，禁止重发")
                if self._health.get("status") != "idle":
                    raise RuntimeError("设备未就绪")
                self._seen.add(args[0])
                self._pending = args[0]
            self._active = future
            self._jobs.put((future, action, args, deadline))
        try:
            return future.result(timeout=max(0, deadline - monotonic()))
        except TimeoutError:
            with self._lock:
                if not future.done():
                    future.cancel()
                    self._offline("timeout")
                    raise TimeoutError("设备通信超时，需按原命令编号核实") from None
            return future.result()

    def submit(self, command_id, step, now):
        """
        向空闲设备提交新命令，拒绝重复标识或未核实前的再次提交。
        Args:
            command_id (str): 用于跟踪同一命令的唯一标识。
            step (dict): 待派发的设备步骤定义。
            now (float): 当前虚拟时间，单位为秒。
        Returns:
            dict: 驱动返回的命令受理状态。
        """
        return self._call("submit", command_id, step, now)

    def query(self, command_id, now):
        """
        使用原始命令标识向设备核实执行结果。
        Args:
            command_id (str): 用于跟踪同一命令的唯一标识。
            now (float): 当前虚拟时间，单位为秒。
        Returns:
            dict: 驱动返回的命令状态及可用的执行凭据。
        """
        return self._call("query", command_id, now)

    def close(self):
        """
        通知通信线程退出，中断等待中的调用并将设备标记为离线。
        Args:
            无。
        Returns:
            None: 无返回值。
        """
        self._stop.set()
        with self._lock:
            if self._active is not None and not self._active.done():
                self._active.set_exception(ConnectionError("设备连接已关闭"))
            self._jobs.put(None)
        self._worker.join(self.policy.timeout)
        with self._lock:
            self._offline("closed")
