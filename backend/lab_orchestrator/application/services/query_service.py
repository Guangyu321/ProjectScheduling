"""Publish a detached station view and read persisted data on independent connections."""

import asyncio
from bisect import bisect_right
from contextlib import closing, suppress
from copy import deepcopy
from operator import itemgetter
from threading import Lock
from uuid import uuid4

from ...devices.catalog import catalog
from ...persistence.repositories import Repository
from ...workflows.recipes import operation_catalog, validate_custom_action
from .device_service import DeviceService
from .draft_service import DraftService
from .recipe_service import RecipeService


class QueryService:
    MEMORY = {"state", "devices", "device", "drivers", "validate_custom_action"}
    DATABASE = {
        "bootstrap",
        "draft",
        "recipes",
        "recipe_catalog",
        "simulations",
        "history",
        "events",
        "live_alarms",
        "alarm_history",
    }

    def __init__(self):
        """
        初始化查询视图的互斥锁和异步订阅者集合。
        Args:
            无。
        Returns:
            None: 无返回值。
        """
        self.lock = Lock()
        self._waiters = set()

    def publish(self, station, devices, state=None):
        # Only the controller may inspect the engine, health or the bound namespace.
        """
        生成独立的工作站查询视图，切换发布版本并唤醒当前订阅者。
        Args:
            station (Station): 控制线程持有的工作站及其当前批次。
            devices (DeviceService): 提供设备驱动信息的服务。
            state (dict 或 None): 已生成的工作站快照，省略时从工作站读取，默认为 None。
        Returns:
            None: 无返回值。
        """
        if state is None:
            state = station.state()
        # 引擎替换命令行、追加事件时均产生新列表，旧视图可安全复用。
        shared = {id(state[key]): state[key] for key in ("events", "commands")}
        view = deepcopy(
            {
                "revision": uuid4().hex,
                "state": state,
                "available": station.available_cell(station.last_device_states),
                "cell": station.cell,
                "configuration": station.configuration,
                "workcell": station.workcell_view,
                "flow": station.flow,
                "driver_keys": station.registry.keys(),
                "drivers": devices.drivers(),
                "path": station.panel.path,
                "scope": station.panel.scope,
            },
            shared,
        )
        with self.lock:
            self._view = view
            waiters, self._waiters = self._waiters, set()
        self._notify(waiters)

    def mark_stale(self, message):
        """
        保留上一次快照并发布过期标记和错误原因。
        Args:
            message (str): 供客户端显示的状态同步错误。
        Returns:
            None: 无返回值。
        """
        with self.lock:
            state = {
                **self._view["state"],
                "service_error": message,
                "snapshot_stale": True,
            }
            self._view = {**self._view, "state": state, "revision": uuid4().hex}
            waiters, self._waiters = self._waiters, set()
        self._notify(waiters)

    @staticmethod
    def _notify(waiters):
        # One wake-up per waiting connection. No snapshots accumulate for slow readers.
        """
        在各自的事件循环上唤醒等待更新的连接，每个连接只通知一次。
        Args:
            waiters (set): 由事件循环和异步事件组成的等待集合。
        Returns:
            None: 无返回值。
        """
        for loop, event in waiters:
            with suppress(RuntimeError):  # The server loop may have closed.
                loop.call_soon_threadsafe(event.set)

    async def next_state(self, after_seq, run_id=None, since=None, *, wait=True):
        """
        在同一把锁下比对发布版本和登记订阅，避免漏掉更新。
        Args:
            after_seq (int): 客户端已接收的最后一个事件序号，初次读取时为 0。
            run_id (str 或 None): 客户端上次读取的批次标识，用于判断是否重置事件游标，默认为 None。
            since (str 或 None): 客户端上次收到的状态发布版本，与控制版本相互独立，默认为 None。
            wait (bool): 当前版本无变化时是否等待下一次发布，默认为 True。
        Returns:
            dict: 工作站快照及事件数据，游标与版本都未变化时可仅含 unchanged 标志。
        """
        if not wait:
            return self._state_since(self.view(), after_seq, run_id, since)
        event = asyncio.Event()
        waiter = (asyncio.get_running_loop(), event)
        with self.lock:
            view = self._view
            if since == view["revision"]:
                self._waiters.add(waiter)
                view = None
        if view is None:
            try:
                await event.wait()
            finally:
                with self.lock:
                    self._waiters.discard(waiter)
            view = self.view()
        return self._state_since(view, after_seq, run_id, since)

    def view(self):
        """
        加锁读取当前已发布的视图引用。
        Args:
            无。
        Returns:
            dict: 供内部只读访问的工作站视图。
        """
        with self.lock:
            return self._view

    def memory(self, action, payload):
        """
        从已发布视图执行状态或设备查询，复制结果以隔离调用方修改。
        Args:
            action (str): 请求的服务操作名称。
            payload (dict): 与本次操作对应的请求字段。
        Returns:
            dict 或 list: 对应查询结果的独立副本。
        """
        view = self.view()
        state = view["state"]
        if action == "state" and "after_seq" in payload:
            result = self._state_since(view, **payload)
        elif action == "devices":
            result = DeviceService.list_devices(state, payload)
        elif action == "device":
            result = DeviceService.device(state, view["configuration"], **payload)
        elif action == "debug_device":
            result = DeviceService.debug_device(
                view["cell"], state["workcell_revision"], **payload
            )
        elif action == "validate_custom_action":
            validate_custom_action(view["cell"], payload.get("step"))
            result = {"step": payload.get("step")}
        else:
            result = view[action]
        return deepcopy(result)

    @staticmethod
    def _state_since(view, after_seq, run_id=None, since=None):
        """
        按同批次事件游标提取增量，跨批次或游标越界时重置事件列表。
        Args:
            view (dict): 含发布版本和状态的工作站视图。
            after_seq (int): 客户端已接收的最后一个事件序号，初次读取时为 0。
            run_id (str 或 None): 客户端上次读取的批次标识，用于判断是否重置事件游标，默认为 None。
            since (str 或 None): 客户端上次收到的状态发布版本，与控制版本相互独立，默认为 None。
        Returns:
            dict: 工作站快照及事件数据，游标与版本都未变化时可仅含 unchanged 标志。
        """
        state = view["state"]
        events = state["events"]
        last = events[-1]["seq"] if events else 0
        same = run_id == state["run_id"] and 0 <= after_seq <= last
        if same and since == view["revision"] and after_seq == last:
            return {"unchanged": True}
        start = bisect_right(events, after_seq, key=itemgetter("seq")) if same else 0
        return {
            **state,
            "state_revision": view["revision"],
            "events": events[start:],
            "events_reset": not same,
        }

    def database(self, action, payload):
        """
        使用独立只读事务查询当前站点的配置、流程或历史数据。
        Args:
            action (str): 请求的服务操作名称。
            payload (dict): 与本次操作对应的请求字段。
        Returns:
            dict、list 或 None: 初始化数据、查询记录或尚未保存的草稿。
        """
        view = self.view()
        with closing(Repository(view["path"], read_scope=view["scope"])) as panel:
            with panel.transaction():
                if action == "bootstrap":
                    return deepcopy(
                        {
                            "workcell": view["workcell"],
                            "workflow": view["flow"],
                            "driver_keys": view["driver_keys"],
                            "mode": "simulation",
                            "operation_catalog": operation_catalog(view["cell"]),
                            "default_recipe": DraftService.starter_recipe(
                                panel, view["cell"], view["flow"]
                            ),
                            "draft": panel.meta("draft"),
                            "custom_actions": panel.meta("custom_actions", []),
                            "device_catalog": catalog().devices,
                            "device_profiles": catalog().options,
                            "workcell_revision": view["state"]["workcell_revision"],
                        }
                    )
                if action == "draft":
                    return panel.meta("draft")
                if action == "simulations":
                    return panel.recipes(True, payload.get("q", ""))
                if action in ("recipes", "recipe_catalog"):
                    recipes = RecipeService.recipe_catalog(panel)
                    return recipes["records"] if action == "recipes" else recipes
                sessions = None
                if action in ("live_alarms", "alarm_history"):
                    records = panel.meta("batch_group") or [panel.meta("current")]
                    sessions = [r["session_id"] for r in records if r]
                return panel.query(action, sessions, **payload)
