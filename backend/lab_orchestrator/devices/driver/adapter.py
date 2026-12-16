"""Durable submit/query adapter for the simulated device-author interface."""

import copy
import json
import math
from queue import Empty, Queue
from threading import Event

from .driver_base import CommonStatus, finite_time
from .registry import create_device
from ..simulator import Simulator
from ...persistence.storage import digest, encode


class DriverAdapter(Simulator):
    """Keep the legacy actions ledger; record dispatch intent before do_task.

    Only the owning thread accesses MySQL. Callbacks from any thread enqueue
    evidence; submit/query drain it. An intent without durable evidence after
    restart is unknown, never a reason to repeat a device action.
    """

    def __init__(self, config, path, device=None):
        """
        创建仅用于模拟的驱动适配器，核对设备标识并初始化设备和命令账本。
        Args:
            config (dict): 含设备标识、类型和能力列表的配置。
            path (str 或 Path): 用于区分数据库记录范围的逻辑路径。
            device (DriverBase 或 None): 注入的模拟设备，缺省时根据配置创建，默认为 None。
        Returns:
            None: 无返回值。
        """
        self.config = copy.deepcopy(config)
        self.device = device if device is not None else create_device(self.config)
        self._closed_event = Event()
        self._completions = Queue()
        self._pending = set()
        self._now = 0.0
        self.db = None
        try:
            if self.device.device_name != self.config["id"]:
                raise ValueError("Driver instance does not match configured device")
            if self.device.simulation_only is not True:
                raise ValueError("This adapter supports simulation only")
            super().__init__(path, faults=self.config.get("faults"))
            if self.device.init_driver(self.device.device_name) is not True:
                raise RuntimeError("Device initialization failed")
            self._refresh_status()
        except BaseException:
            self.close()
            raise

    def _check_open(self, now):
        """
        检查适配器是否打开以及时间是否合法，记录已见的最大虚拟时间。
        Args:
            now (float): 当前虚拟时间，单位为秒。
        Returns:
            None: 无返回值。
        """
        if self._closed_event.is_set():
            raise RuntimeError("Driver adapter is closed")
        if not finite_time(now):
            raise ValueError("Simulation time must be finite and non-negative")
        self._now = max(self._now, now)

    def _callback(self, command_id):
        """
        为指定命令创建接收设备完成信息的回调。
        Args:
            command_id (str): 用于跟踪同一次执行的命令标识。
        Returns:
            Callable: 接收一份完成凭据并将其放入队列的函数。
        """
        def completed(evidence):
            """
            复制完成凭据并入队，忽略适配器关闭后到达的回调。
            Args:
                evidence (dict): 设备返回的状态、结束时间和动作结果。
            Returns:
                None: 无返回值。
            """
            if self._closed_event.is_set():
                return
            try:
                snapshot = copy.deepcopy(evidence)
            except Exception:
                snapshot = None
            self._completions.put((command_id, snapshot))

        return completed

    @staticmethod
    def _valid_evidence(command, evidence):
        """
        核对命令的结束时间、步骤和样品板标识以及动作特有的结果。
        Args:
            command (Row): 从账本读取的命令记录。
            evidence (object): 待验证的设备回调内容。
        Returns:
            bool: 成功凭据满足该命令的校验要求时为 True。
        """
        if not isinstance(evidence, dict) or evidence.get("state") != "succeeded":
            return False
        ended = evidence.get("ended")
        if not finite_time(ended) or ended < command["started"]:
            return False
        step = json.loads(command["body"])
        result = evidence.get("result")
        if not isinstance(result, dict):
            return False
        if (
            result.get("step_id") != step["id"]
            or result.get("plate_id") != step["plate_id"]
        ):
            return False
        if (
            step["kind"] == "transport"
            and result.get("confirmed_location") != step["target"]
        ):
            return False
        if (
            step["capability"] == "identity.scan"
            and result.get("barcode") != step["parameters"]["expected_barcode"]
        ):
            return False
        if step["capability"] == "fluorescence.measure":
            value = result.get("value")
            if (
                type(value) not in (int, float)
                or not math.isfinite(value)
                or not isinstance(result.get("unit"), str)
                or not result["unit"].strip()
                or result.get("method_id") != step["parameters"]["method_id"]
            ):
                return False
        return True

    def _drain(self):
        """
        读取回调队列并持久化有效结果，将无法验证的命令标记为未知。
        Args:
            无。
        Returns:
            None: 无返回值。
        """
        while True:
            try:
                command_id, evidence = self._completions.get_nowait()
            except Empty:
                break
            command = self.db.execute(
                "SELECT * FROM driver_commands WHERE scope_id=@scope_id AND id=%s",
                (command_id,),
            ).fetchone()
            if (
                command is None
                or self.db.execute(
                    "SELECT 1 FROM actions WHERE scope_id=@scope_id AND id=%s",
                    (command_id,),
                ).fetchone()
            ):
                continue
            # Validate with the actual persistence serializer before consuming
            # this completion. Format errors must become durable uncertainty,
            # not leave a dequeued callback looking like an active operation.
            serialized = None
            try:
                if self._valid_evidence(command, evidence):
                    serialized = encode(evidence["result"])
                    serialized.encode("utf-8")
            except (
                ValueError,
                TypeError,
                KeyError,
                OverflowError,
                RecursionError,
                UnicodeError,
            ):
                serialized = None
            with self.db:
                if serialized is not None:
                    self.db.execute(
                        "INSERT INTO actions VALUES(@scope_id,%s,%s,%s,%s,%s,%s,%s)",
                        (
                            command_id,
                            command["payload_hash"],
                            command["step_id"],
                            command["started"],
                            float(evidence["ended"]),
                            command["fault"],
                            serialized,
                        ),
                    )
                    self.db.execute(
                        "UPDATE driver_commands SET outcome='succeeded' WHERE scope_id=@scope_id AND id=%s",
                        (command_id,),
                    )
                else:
                    self.db.execute(
                        "UPDATE driver_commands SET outcome='unknown' WHERE scope_id=@scope_id AND id=%s",
                        (command_id,),
                    )
            self._pending.discard(command_id)

    def _refresh_status(self):
        """
        根据命令记录、待处理回调和虚拟时间更新设备的未知、忙碌或空闲状态。
        Args:
            无。
        Returns:
            None: 无返回值。
        """
        unknown = (
            self.db.execute(
                "SELECT 1 FROM actions WHERE scope_id=@scope_id AND fault='unknown' LIMIT 1"
            ).fetchone()
            is not None
        )
        busy = (
            self.db.execute(
                "SELECT 1 FROM actions WHERE scope_id=@scope_id AND fault!='unknown' AND ended>%s LIMIT 1",
                (self._now,),
            ).fetchone()
            is not None
        )
        unfinished = self.db.execute(
            """SELECT c.id,c.outcome FROM driver_commands c
            LEFT JOIN actions a ON a.scope_id=c.scope_id AND a.id=c.id WHERE c.scope_id=@scope_id AND a.id IS NULL"""
        ).fetchall()
        for row in unfinished:
            if row["outcome"] == "unknown" or row["id"] not in self._pending:
                unknown = True
            else:
                busy = True
        self.device.update_status(
            self.device.device_name,
            (
                CommonStatus.unknown
                if unknown
                else CommonStatus.busy if busy else CommonStatus.idle
            ),
        )

    def submit(self, command_id, step, now):
        """
        先记录命令再调用设备，重复提交相同命令时查询已有状态。
        Args:
            command_id (str): 用于跟踪同一次执行的命令标识。
            step (dict): 包含设备、样品板和动作参数的步骤定义。
            now (float): 当前虚拟时间，单位为秒。
        Returns:
            dict: 命令状态为 running、succeeded 或 unknown，成功时附带结束时间和结果。
        """
        self._check_open(now)
        step = copy.deepcopy(step)
        payload_hash = digest(step)
        self._drain()
        prior = self.db.execute(
            """SELECT payload_hash FROM actions WHERE scope_id=@scope_id AND id=%s
            UNION ALL SELECT payload_hash FROM driver_commands WHERE scope_id=@scope_id AND id=%s""",
            (command_id, command_id),
        ).fetchall()
        if prior:
            if any(row["payload_hash"] != payload_hash for row in prior):
                raise ValueError("Command id payload conflict")
            return self.query(command_id, now)
        params = {
            "command_id": command_id,
            "device_name": self.device.device_name,
            "step": step,
            "now": now,
        }
        self.device.validate_task(params)
        previous = self.db.execute(
            """SELECT 1 FROM actions WHERE scope_id=@scope_id AND step_id=%s
            UNION ALL SELECT 1 FROM driver_commands WHERE scope_id=@scope_id AND step_id=%s LIMIT 1""",
            (step["id"], step["id"]),
        ).fetchone()
        fault = "" if previous else self.faults.get(step["id"], "")
        with self.db:
            self.db.execute(
                "INSERT INTO driver_commands VALUES(@scope_id,%s,%s,%s,%s,%s,%s,%s)",
                (
                    command_id,
                    payload_hash,
                    step["id"],
                    now,
                    encode(step),
                    fault,
                    "pending",
                ),
            )
        self._pending.add(command_id)
        try:
            self.device.do_task(params, self._callback(command_id))
        except Exception:
            self._pending.discard(command_id)
            with self.db:
                self.db.execute(
                    "UPDATE driver_commands SET outcome='unknown' WHERE scope_id=@scope_id AND id=%s",
                    (command_id,),
                )
            self._drain()
            self._refresh_status()
            raise
        self._drain()
        self._refresh_status()
        if fault:
            raise TimeoutError("Simulated acknowledgement loss")
        return {"state": "running"}

    def query(self, command_id, now):
        """
        处理待收回调并按虚拟时间查询命令，未到结束时间时保留运行状态。
        Args:
            command_id (str): 用于跟踪同一次执行的命令标识。
            now (float): 当前虚拟时间，单位为秒。
        Returns:
            dict: 命令状态为 running、succeeded 或 unknown，成功时附带结束时间和结果。
        """
        self._check_open(now)
        self._drain()
        if self.db.execute(
            "SELECT 1 FROM actions WHERE scope_id=@scope_id AND id=%s", (command_id,)
        ).fetchone():
            result = super().query(command_id, now)
        else:
            row = self.db.execute(
                "SELECT outcome,fault FROM driver_commands WHERE scope_id=@scope_id AND id=%s",
                (command_id,),
            ).fetchone()
            running = (
                row is not None
                and row["outcome"] == "pending"
                and row["fault"] != "unknown"
                and command_id in self._pending
            )
            result = {"state": "running" if running else "unknown"}
        self._refresh_status()
        return result

    def describe(self):
        """
        列出适配器的设备类型、可用动作和控制能力。
        Args:
            无。
        Returns:
            dict: 驱动特性和设备支持的动作清单。
        """
        return {
            **super().describe(),
            "name": type(self.device).__name__,
            "kind": self.config["kind"],
            "actions": sorted(self.device.actions),
            "supports_position_feedback": "plate.transport" in self.device.actions,
        }

    def health(self):
        """
        汇总适配器连接状态和设备最新快照。
        Args:
            无。
        Returns:
            dict: 在线标志、模拟模式及设备同步数据。
        """
        if not self._closed_event.is_set():
            self._drain()
            self._refresh_status()
        return {
            "online": not self._closed_event.is_set(),
            "mode": "simulation",
            **self.device.sync_data(self.device.device_name),
        }

    def execution_count(self):
        """
        合并新旧命令账本并按命令标识去重计数。
        Args:
            无。
        Returns:
            int: 当前设备记录的唯一命令数。
        """
        if self._closed_event.is_set():
            raise RuntimeError("Driver adapter is closed")
        return self.db.execute(
            "SELECT COUNT(*) FROM (SELECT id FROM actions WHERE scope_id=@scope_id UNION SELECT id FROM driver_commands WHERE scope_id=@scope_id) AS all_commands"
        ).fetchone()[0]

    def close(self):
        """
        停止接收回调并依次关闭设备和账本连接。
        Args:
            无。
        Returns:
            None: 无返回值。
        """
        if not self._closed_event.is_set():
            self._closed_event.set()
            try:
                self.device.close()
            finally:
                super().close()
