"""Bounded admission and process-local request receipts. Never retain payloads or results."""

from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor
from threading import BoundedSemaphore, Lock
from time import monotonic
from uuid import uuid4

from ..core.exceptions import LabFlowError
from ..core.logging import http_request_id


class RequestTimeout(TimeoutError, LabFlowError):
    def __init__(self, status):
        """
        根据请求是否已进入执行阶段构造超时异常。
        Args:
            status (dict): 标明请求已取消或仍在运行的状态回执。
        Returns:
            None: 无返回值。
        """
        self.status = status
        super().__init__(
            "等待超时，已取消，未进入执行阶段"
            if status["status"] == "cancelled"
            else "等待超时，已开始执行，请查询结果，勿重复提交"
        )


class QueueBusy(RuntimeError, LabFlowError):
    def __init__(self, status):
        """
        保存被拒绝的请求回执并构造队列已满异常。
        Args:
            status (dict): 记录请求被拒绝的状态回执。
        Returns:
            None: 无返回值。
        """
        self.status = status
        super().__init__("队列已满，请稍后重试")


class RequestLog:
    def __init__(self, limit=1024):
        """
        初始化活动请求和近期完成记录的线程安全索引。
        Args:
            limit (int): 最多保留的已结束请求数，默认为 1024。
        Returns:
            None: 无返回值。
        """
        self.lock = Lock()
        self.active = {}
        self.recent = OrderedDict()
        self.limit = limit

    def start(self, action, timeout):
        """
        创建带统一截止时间的请求并加入活动索引。
        Args:
            action (str): 请求的服务操作名称。
            timeout (float): 请求各阶段共用的最长等待时间，单位为秒。
        Returns:
            Request: 已登记且处于排队状态的请求。
        """
        request = Request(self, action, timeout)
        with self.lock:
            self.active[request.id] = request
        return request

    def lookup(self, request_id):
        """
        从活动请求和近期记录中查找回执。
        Args:
            request_id (str): 服务为本次请求分配的标识。
        Returns:
            dict 或 None: 含请求状态和耗时的回执，找不到记录时为 None。
        """
        with self.lock:
            request = self.active.get(request_id) or self.recent.get(request_id)
            return request.snapshot() if request else None


class Request:
    """One deadline across admission, optional validation and the final operation."""

    def __init__(self, log, action, timeout):
        """
        为请求设置标识、初始排队状态及各阶段共用的截止时间。
        Args:
            log (RequestLog): 负责保存请求状态的索引。
            action (str): 请求的服务操作名称。
            timeout (float): 请求各阶段共用的最长等待时间，单位为秒。
        Returns:
            None: 无返回值。
        """
        self.log = log
        self.id = http_request_id.get() or uuid4().hex
        self.action = action
        self.created = monotonic()
        self.deadline = self.created + timeout
        self.status = "queued"
        self.queued_at = self.created
        self.wait = 0
        self.finished = None
        self.timed_out = False

    def snapshot(self):
        """
        读取请求状态及累计排队时间，不保留业务输入或结果。
        Args:
            无。
        Returns:
            dict: 请求标识、操作名、状态、超时标志以及毫秒计时。
        """
        end = self.finished or monotonic()
        waiting = end - self.queued_at if self.status == "queued" else 0
        return {
            "request_id": self.id,
            "action": self.action,
            "status": self.status,
            "timed_out": self.timed_out,
            "queue_ms": round((self.wait + waiting) * 1000, 2),
            "elapsed_ms": round((end - self.created) * 1000, 2),
        }

    def _finish(self, status):
        # Called with log.lock held. Only metadata survives completion.
        """
        持有请求日志锁时结束计时，将请求移入近期记录并淘汰超额项。
        Args:
            status (str): 要写入的最终请求状态。
        Returns:
            None: 无返回值。
        """
        self.finished = monotonic()
        if self.status == "queued":
            self.wait += self.finished - self.queued_at
        self.status = status
        del self.log.active[self.id]
        self.log.recent[self.id] = self
        if len(self.log.recent) > self.log.limit:
            self.log.recent.popitem(last=False)

    def _expire(self):
        """
        标记等待超时并取消尚未进入执行阶段的请求。
        Args:
            无。
        Returns:
            RequestTimeout: 携带当前回执的超时异常实例。
        """
        self.timed_out = True
        if self.status != "running":
            self._finish("cancelled")
        return RequestTimeout(self.snapshot())

    def step(self, submit, operation, *, preparing=False):
        """
        在剩余期限内提交并等待一个阶段，超时的准备阶段不能自行触发写入。
        Args:
            submit (Callable): 接收执行函数并返回是否接纳的提交接口。
            operation (Callable): 在目标执行环境中调用的业务操作。
            preparing (bool): 是否为只做准备、成功后仍需继续的阶段，默认为 False。
        Returns:
            object: 当前阶段的操作结果。
        """
        future = Future()
        with self.log.lock:
            if self.status != "queued":
                self.status = "queued"
                self.queued_at = monotonic()
            if monotonic() >= self.deadline:
                raise self._expire()

        def run(*args):
            # Timeout and entry into the irreversible stage are mutually exclusive.
            """
            在锁内检查取消和超时状态，将执行结果或异常传递给等待方。
            Args:
                *args (tuple): 提交方传给操作的位置参数，如当前控制会话。
            Returns:
                None: 无返回值。
            """
            with self.log.lock:
                if self.finished:
                    return
                if monotonic() >= self.deadline:
                    future.set_exception(self._expire())
                    return
                self.wait += monotonic() - self.queued_at
                self.status = "preparing" if preparing else "running"
            try:
                value = operation(*args)
            except BaseException as exc:
                with self.log.lock:
                    if not self.finished:
                        self._finish("failed")
                    future.set_exception(exc)
            else:
                with self.log.lock:
                    if not preparing:
                        self._finish("succeeded")
                    future.set_result(value)

        try:
            accepted = submit(run)
        except BaseException:
            with self.log.lock:
                self._finish("failed")
            raise
        if not accepted:
            with self.log.lock:
                self._finish("rejected")
                raise QueueBusy(self.snapshot())
        try:
            return future.result(timeout=max(0, self.deadline - monotonic()))
        except TimeoutError:
            with self.log.lock:
                if not future.done():
                    raise self._expire() from None
            # Preserve a TimeoutError raised by the operation itself.
            return future.result()

    def complete(self, value):
        """
        将无需后续阶段的请求登记为成功并返回已有结果。
        Args:
            value (object): 已经得到的业务结果。
        Returns:
            object: 调用方传入的结果。
        """
        with self.log.lock:
            self._finish("succeeded")
        return value


class BoundedPool:
    """Limit running + queued tasks, including timed-out entries until dequeued."""

    def __init__(self, name, workers, capacity):
        """
        创建同时限制运行数和排队数的工作线程池。
        Args:
            name (str): 工作线程名称前缀。
            workers (int): 最大工作线程数。
            capacity (int): 运行中和排队中的任务总数上限。
        Returns:
            None: 无返回值。
        """
        self.slots = BoundedSemaphore(capacity)
        self.executor = ThreadPoolExecutor(workers, thread_name_prefix=name)

    def submit(self, run):
        """
        尝试取得一个任务名额，任务结束或提交失败时释放名额。
        Args:
            run (Callable): 要执行的无参任务。
        Returns:
            bool: 成功提交时为 True，容量已满时为 False。
        """
        if not self.slots.acquire(blocking=False):
            return False
        try:
            self.executor.submit(run).add_done_callback(lambda _: self.slots.release())
        except BaseException:
            self.slots.release()
            raise
        return True

    def close(self):
        """
        关闭线程池并等待已提交的任务结束。
        Args:
            无。
        Returns:
            None: 无返回值。
        """
        self.executor.shutdown()
