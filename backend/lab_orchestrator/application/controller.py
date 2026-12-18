"""Serialize requests and timed updates on the thread that owns the session."""

from concurrent.futures import Future
from queue import Empty, Queue
import threading
import time

from .requests import RequestLog


class Controller:
    def __init__(self, session_factory, auto_interval, *, capacity=12, timeout=30):
        """
        启动持有会话的控制线程，校验自动推进间隔、队列容量及等待期限。
        Args:
            session_factory (Callable): 在控制线程内创建会话上下文的工厂。
            auto_interval (float 或 None): 自动推进间隔，范围为 0.05 至 60 秒，None 表示手动推进。
            capacity (int): 可排队的控制请求数，另为关闭通知预留一个位置，默认为 12。
            timeout (float): 请求各阶段共用的最长等待时间，单位为秒，默认为 30。
        Returns:
            None: 无返回值。
        """
        if auto_interval is not None and (
            type(auto_interval) not in (int, float) or not 0.05 <= auto_interval <= 60
        ):
            raise ValueError("auto_interval must be between 0.05 and 60 seconds")
        self._interval = auto_interval
        if (
            type(capacity) is not int
            or capacity < 1
            or not 0 < timeout <= threading.TIMEOUT_MAX
        ):
            raise ValueError("capacity and timeout must be positive")
        self.timeout = timeout
        self.requests = RequestLog()
        # Keep a slot for the shutdown marker even under full load.
        self._queue = Queue(maxsize=capacity + 1)
        self._ready = Future()
        self._drained = threading.Event()
        self._lock = threading.Lock()
        self._closed = False
        self._thread = threading.Thread(
            target=self._worker,
            args=(session_factory,),
            name="lab-controller",
            daemon=True,
        )
        self._thread.start()
        self._ready.result()

    def call(self, action, **payload):
        """
        登记请求并等待控制线程分派操作，收到关闭指令时结束服务。
        Args:
            action (str): 请求的服务操作名称。
            **payload (dict): 传给操作的关键字参数。
        Returns:
            object: 会话操作的结果，关闭时返回 None。
        """
        if action == "close":
            return self.close()
        request = self.requests.start(action, self.timeout)
        return request.step(
            self.submit, lambda session: session.dispatch(action, payload)
        )

    def request_status(self, request_id):
        """
        查询控制器记录的请求进度。
        Args:
            request_id (str): 服务为本次请求分配的标识。
        Returns:
            dict 或 None: 含请求状态和耗时的回执，找不到记录时为 None。
        """
        return self.requests.lookup(request_id)

    def submit(self, run):
        """
        尝试将操作放入控制队列，控制器关闭后拒绝提交。
        Args:
            run (Callable): 接收当前控制会话的操作函数。
        Returns:
            bool: 入队成功时为 True，队列已满时为 False。
        """
        with self._lock:
            if self._closed:
                raise RuntimeError("Control service is closed")
            if self._queue.qsize() >= self._queue.maxsize - 1:
                return False
            self._queue.put_nowait(run)
            return True

    def close(self):
        """
        停止接收请求，等待队列处理完毕和控制线程释放资源。
        Args:
            无。
        Returns:
            None: 无返回值。
        """
        with self._lock:
            if not self._closed:
                self._closed = True
                self._queue.put_nowait(None)
        # 与普通请求一样，先等待队列处理完毕，再单独等待资源释放。
        if not self._drained.wait(30):
            raise TimeoutError("Controller did not drain pending requests")
        self._thread.join(20)
        if self._thread.is_alive():
            raise RuntimeError("Controller did not shut down")

    def _worker(self, session_factory):
        """
        在控制线程内建立和清理会话，退出时通知仍在排队的请求。
        Args:
            session_factory (Callable): 在控制线程内创建会话上下文的工厂。
        Returns:
            None: 无返回值。
        """
        try:
            with session_factory() as session:
                self._ready.set_result(True)
                try:
                    self._serve(session)
                finally:
                    self._drained.set()
        except BaseException as exc:
            if not self._ready.done():
                self._ready.set_exception(exc)
            else:
                raise
        finally:
            with self._lock:
                self._closed = True
            while not self._queue.empty():
                item = self._queue.get_nowait()
                if item is not None:
                    item(_ClosedSession())

    def _serve(self, session):
        """
        依次执行队列中的任务，在到达预定时刻时推进模拟。
        Args:
            session (_PanelSession): 控制线程持有的工作站会话。
        Returns:
            None: 无返回值。
        """
        interval = self._interval
        deadline = time.monotonic() + interval if interval else None
        while True:
            timeout = max(0, deadline - time.monotonic()) if interval else None
            try:
                item = self._queue.get(timeout=timeout)
            except Empty:
                pass
            else:
                if item is None:
                    return
                item(session)
            if interval and time.monotonic() >= deadline:
                session.auto_tick()
                deadline = time.monotonic() + interval


class _ClosedSession:
    def dispatch(self, *args, **kwargs):
        """
        在控制线程退出后向排队请求报告服务已关闭。
        Args:
            *args (tuple): 原分派调用的位置参数。
            **kwargs (dict): 原分派调用的关键字参数。
        Returns:
            NoReturn: 始终抛出 RuntimeError。
        """
        raise RuntimeError("Control service is closed")
