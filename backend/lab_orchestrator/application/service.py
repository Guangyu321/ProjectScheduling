"""Stable entry point for the HTTP API and local clients."""

from contextlib import contextmanager
from copy import deepcopy
from threading import Event

from .controller import Controller
from .requests import BoundedPool
from .services.alarm_service import AlarmService
from .services.batch_service import BatchNotFoundError, BatchService
from .services.device_service import DeviceService
from .services.draft_service import DraftService
from .services.history_service import HistoryService
from .services.preview import PreviewPlan
from .services.query_service import QueryService
from .services.recipe_service import RecipeService
from .services.simulation_service import SimulationService
from .station import Station

__all__ = ["PanelService", "BatchNotFoundError"]


class PanelService:
    def __init__(
        self,
        directory,
        auto_interval=0.3,
        *,
        workcell_path=None,
        simulations_path=None,
        request_timeout=30,
        control_capacity=12,
    ):
        """
        初始化控制台服务，启动工作线程并等待工作站就绪。
        Args:
            directory (str 或 Path): 区分工作站和批次数据的逻辑目录。
            auto_interval (float 或 None): 自动推进间隔，范围为 0.05 至 60 秒，传入 None 时关闭自动推进，默认为 0.3。
            workcell_path (str 或 Path 或 None): 初始配置，未指定时依次查找数据目录和包内 config 目录下的 workcell.json，默认为 None。
            simulations_path (str 或 Path 或 None): 首次初始化时可选的模拟流程导入目录，默认为 None。
            request_timeout (float): 调用方等待秒数，包括预演和提交前排队，默认为 30。
            control_capacity (int): 同时等待控制线程的最大请求数，默认为 12。
        Returns:
            None: 无返回值。
        """
        self._queries = QueryService()
        self._closed = Event()
        self._controller = Controller(
            lambda: _session(directory, workcell_path, simulations_path, self._queries),
            auto_interval,
            capacity=control_capacity,
            timeout=request_timeout,
        )
        self._readers = BoundedPool("lab-query", workers=4, capacity=8)
        self._previews = BoundedPool("lab-preview", workers=2, capacity=6)

    def request_status(self, request_id):
        """
        查询服务收到的请求是否已完成、超时或被拒绝。
        Args:
            request_id (str): 服务为本次请求分配的标识。
        Returns:
            dict 或 None: 含请求状态和耗时的回执，找不到记录时为 None。
        """
        return self._controller.request_status(request_id)

    async def next_state(self, *, after_seq, run_id=None, since=None, wait=True):
        """
        读取最新工作站状态或等待下一次发布，按批次和事件序号返回增量。
        Args:
            after_seq (int): 客户端已接收的最后一个事件序号，初次读取时为 0。
            run_id (str 或 None): 客户端上次读取的批次标识，用于判断是否重置事件游标，默认为 None。
            since (str 或 None): 客户端上次收到的状态发布版本，与控制版本相互独立，默认为 None。
            wait (bool): 当前版本无变化时是否等待下一次发布，默认为 True。
        Returns:
            dict: 工作站快照及事件数据，游标与版本都未变化时可仅含 unchanged 标志。
        """
        return await self._queries.next_state(after_seq, run_id, since, wait=wait)

    def call(self, action, **payload):
        """
        按操作类型分派内存查询、数据库读取、预演或控制请求，各阶段共用等待期限。
        Args:
            action (str): 请求的服务操作名称。
            **payload (dict): 传给操作的关键字参数。
        Returns:
            dict、list 或 None: 操作结果、查询记录或空结果。
        """
        if action == "close":
            return self.close()
        if self._closed.is_set():
            raise RuntimeError("Control service is closed")
        controller = self._controller
        if action in self._queries.MEMORY or (
            action == "debug_device" and payload.get("submission") is None
        ):
            request = controller.requests.start(action, controller.timeout)
            return request.step(_inline, lambda: self._queries.memory(action, payload))
        if action in self._queries.DATABASE:
            request = controller.requests.start(action, controller.timeout)
            return request.step(
                self._readers.submit, lambda: self._queries.database(action, payload)
            )
        if action == "preview_recipe":
            plan = PreviewPlan(self._queries.view()["available"], payload.get("recipe"))
            request = controller.requests.start(action, controller.timeout)
            return request.step(self._previews.submit, plan.run)
        if action == "save_recipe" or (action == "create" and "recipe" in payload):
            # Check idempotency and versions before simulation, then recheck before writing.
            payload = deepcopy(payload)
            request = controller.requests.start(action, controller.timeout)
            plan = request.step(
                controller.submit,
                lambda session: session.dispatch(action, payload),
                preparing=True,
            )
            if not isinstance(plan, PreviewPlan):
                return request.complete(plan)  # Existing submission key.
            request.step(self._previews.submit, plan.run, preparing=True)
            return request.step(
                controller.submit,
                lambda session: session.dispatch(action, payload, plan),
            )
        return controller.call(action, **payload)

    def close(self):
        """
        停止接收请求并依次关闭读取线程池、预演线程池和控制器。
        Args:
            无。
        Returns:
            None: 无返回值。
        """
        self._closed.set()
        self._readers.close()
        self._previews.close()
        self._controller.close()


def _inline(run):
    """
    在当前线程直接执行任务并报告已接纳。
    Args:
        run (Callable): 要执行的无参任务。
    Returns:
        bool: 执行成功时返回 True。
    """
    run()
    return True


@contextmanager
def _session(directory, workcell_path, simulations_path, queries):
    """
    初始化工作站、恢复批次并发布首份状态，退出会话时关闭工作站。
    Args:
        directory (str 或 Path): 工作站数据的逻辑根目录。
        workcell_path (str 或 Path 或 None): 指定的工作站配置文件，缺省时依次查找数据目录和包内配置。
        simulations_path (str 或 Path 或 None): 首次初始化时可选的模拟流程导入目录。
        queries (QueryService): 发布快照和提供独立查询的服务。
    Returns:
        ContextManager: 进入时提供控制线程专用的工作站会话。
    """
    station = Station(directory, workcell_path, simulations_path)
    try:
        session = _PanelSession(station, queries)
        station.initialize(session.simulations.seed)
        session.batches.restore()
        queries.publish(station, session.devices)
        yield session
    finally:
        station.close()


class _PanelSession:
    """在控制线程内组装各业务服务，统一分派操作。"""

    def __init__(self, station: Station, queries):
        """
        组装共享同一工作站的设备、流程、历史、报警和批次服务。
        Args:
            station (Station): 控制线程持有的工作站及其当前批次。
            queries (QueryService): 发布快照和提供独立查询的服务。
        Returns:
            None: 无返回值。
        """
        self.queries = queries
        self.station = station
        self.devices = DeviceService(station)
        self.recipes = RecipeService(station)
        self.simulations = SimulationService(station)
        self.drafts = DraftService(station)
        self.history = HistoryService(station)
        self.alarms = AlarmService(station)
        self.batches = BatchService(station, self.history, self.alarms)

    _stale = False

    def _mark_stale(self, exc):
        """
        标记快照过期并将状态更新失败的原因通知订阅者。
        Args:
            exc (Exception): 本次处理过程中捕获的异常。
        Returns:
            None: 无返回值。
        """
        self._stale = True
        self.queries.mark_stale(
            f"状态快照已过期，等待重新同步 ({type(exc).__name__}: {exc})"
        )

    def _publish(self, state=None):
        """
        发布工作站快照，发布失败时标记数据过期并向上抛出异常。
        Args:
            state (dict 或 None): 已生成的工作站状态，省略时重新读取，默认为 None。
        Returns:
            None: 无返回值。
        """
        try:
            self.queries.publish(self.station, self.devices, state)
        except Exception as exc:
            self._mark_stale(exc)
            raise
        self._stale = False

    def auto_tick(self):
        """
        自动推进批次或重试发布过期快照，避免重复执行已提交的控制操作。
        Args:
            无。
        Returns:
            None: 无返回值。
        """
        try:
            # Retry publication even for paused or terminal runs. Never replay a write.
            if self._stale or self.batches.auto_tick():
                self._publish()
        except Exception:
            # _publish already exposed the stale revision to readers.
            return

    def dispatch(self, action, payload, preview=None):
        """
        处理刷新和写入请求，在部分控制操作失败后尝试重新发布最新状态。
        Args:
            action (str): 请求的服务操作名称。
            payload (dict): 与本次操作对应的请求字段。
            preview (PreviewPlan 或 None): 已执行的预演计划，尚未完成预演时为空，默认为 None。
        Returns:
            dict、PreviewPlan 或 None: 操作结果、待执行的预演计划或空结果。
        """
        if action == "refresh_state":
            self._publish()
            return self.queries.memory("state", {})
        try:
            return self._dispatch(action, payload, preview)
        except Exception:
            # A summary or snapshot read can fail after committing a control.
            # Re-read the ledger even if the caller received an exception.
            if not self._stale and action in (
                "pause",
                "resume",
                "cancel",
                "terminate",
                "tick",
                "create",
                "select_run",
                "set_device_enabled",
                "create_device",
                "update_device",
                "delete_device",
                *self.alarms.CONTROL_ACTIONS,
            ):
                try:
                    self._publish()
                except Exception:
                    pass
            raise

    def _dispatch(self, action, payload, preview):
        """
        将操作交给对应业务服务，按需发布状态并复制返回给调用方的数据。
        Args:
            action (str): 请求的服务操作名称。
            payload (dict): 与本次操作对应的请求字段。
            preview (PreviewPlan 或 None): 已执行的预演计划，尚未完成预演时为空。
        Returns:
            dict、PreviewPlan 或 None: 操作结果、待执行的预演计划或空结果。
        """
        if action == "register_listener":
            return self.station.register_listener(payload)
        if action == "debug_device":
            return self.devices.debug_device(
                self.station.cell,
                self.station.workcell_revision,
                panel=self.station.panel,
                **payload,
            )
        if action in ("create_simulation", "update_simulation", "delete_simulation"):
            return self.simulations.change(action, payload)
        if action == "save_draft":
            return self.drafts.save(payload)
        if action == "reserve_recipe_id":
            return self.recipes.reserve_recipe_id(**payload)
        if action == "reserve_submission_key":
            return self.batches.reserve_submission_key()
        if action == "save_recipe":
            return self.recipes.save_recipe(payload, preview)
        if action == "rename_recipe":
            return self.recipes.rename_recipe(payload)
        if action == "delete_recipe":
            return self.recipes.delete_recipe(payload)
        if action == "save_custom_action":
            return self.recipes.save_custom_action(payload)
        if action == "select_run":
            result = self.batches.select(payload["run_id"])
        elif action == "set_device_enabled":
            result = self.devices.set_device_enabled(**payload)
        elif action in ("create_device", "update_device", "delete_device"):
            result = self.devices.change_device(
                action.removesuffix("_device"), **payload
            )
        elif action == "create":
            result = self.batches.create(payload, preview)
            if isinstance(result, PreviewPlan):
                return result
            if result["run_id"] != self.station.current["run_id"]:
                # An idempotent retry must not replace the shared station view.
                return deepcopy(result)
        else:
            result = self.batches.control(action, payload)
        self._publish(result)
        # 控制线程和发布视图共享只读的命令、事件，不能交给外部调用者修改。
        return deepcopy(result)
