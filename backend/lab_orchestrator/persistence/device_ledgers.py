"""MySQL implementations of the routing and device command ledgers."""

import json

from ..core.serialization import encode
from .database import Database
from .models import Action, DriverCommand, Route


class RouteLedger:
    def __init__(self, path):
        """
        为命令与设备的路由映射打开独立账本。
        Args:
            path (str 或 Path): 区分账本数据范围的逻辑路径。
        Returns:
            None: 无返回值。
        """
        self.db = Database(path, ("routes",), role="router")

    def bind(self, command_id, device_id, payload_hash):
        """
        向驱动提交前持久化原始目标设备，拒绝命令标识对应不同设备或内容。
        Args:
            command_id (str): 用于跟踪同一命令的唯一标识。
            device_id (str): 目标设备的唯一标识。
            payload_hash (str): 用于核对重复命令内容的步骤摘要。
        Returns:
            None: 无返回值。
        """
        with self.db:
            prior = self.db.one(Route, Route.id == command_id)
            if prior and (
                prior["device_id"] != device_id or prior["payload_hash"] != payload_hash
            ):
                raise ValueError("Command routing identity conflict")
            if not prior:
                self.db.add(
                    Route, id=command_id, device_id=device_id, payload_hash=payload_hash
                )

    def lookup(self, command_id):
        """
        按命令标识查找首次派发的设备。
        Args:
            command_id (str): 用于跟踪同一命令的唯一标识。
        Returns:
            str 或 None: 原设备标识，没有路由记录时为空。
        """
        row = self.db.one(Route, Route.id == command_id, columns=(Route.device_id,))
        return row["device_id"] if row else None

    def close(self):
        """
        关闭路由账本连接。
        Args:
            无。
        Returns:
            None: 无返回值。
        """
        self.db.close()


class DeviceLedger:
    """One connection per device. Only the owning thread may access this object."""

    def __init__(self, path):
        """
        为单台设备打开动作记录和命令意图账本。
        Args:
            path (str 或 Path): 区分账本数据范围的逻辑路径。
        Returns:
            None: 无返回值。
        """
        self.db = Database(path, ("actions", "driver_commands"), role="device")

    def action(self, command_id):
        """
        读取已记录的设备动作并解码执行结果。
        Args:
            command_id (str): 用于跟踪同一命令的唯一标识。
        Returns:
            Row 或 None: 含解码结果的动作记录，未找到时为空。
        """
        row = self.db.one(Action, Action.id == command_id)
        if row is not None:
            row["result"] = json.loads(row["result"])
        return row

    def action_attempted(self, step_id):
        """
        检查指定步骤是否已有动作记录。
        Args:
            step_id (str): 对应的工作流步骤标识。
        Returns:
            bool: 动作表中存在该步骤时为 True。
        """
        return (
            self.db.one(Action, Action.step_id == step_id, columns=(Action.id,))
            is not None
        )

    def record_action(
        self, command_id, payload_hash, step_id, started, ended, fault, result
    ):
        """
        在事务中保存模拟动作的起止时间、故障和序列化结果。
        Args:
            command_id (str): 用于跟踪同一命令的唯一标识。
            payload_hash (str): 用于核对重复命令内容的步骤摘要。
            step_id (str): 对应的工作流步骤标识。
            started (float): 动作开始的虚拟时间，单位为秒。
            ended (float): 动作结束的虚拟时间，单位为秒。
            fault (str): 注入的模拟故障类型，空字符串表示无故障。
            result (dict): 待保存的设备动作结果。
        Returns:
            None: 无返回值。
        """
        with self.db:
            self.db.add(
                Action,
                id=command_id,
                payload_hash=payload_hash,
                step_id=step_id,
                started=started,
                ended=ended,
                fault=fault,
                result=encode(result),
            )

    def action_count(self):
        """
        统计当前设备账本中的动作记录。
        Args:
            无。
        Returns:
            int: 已落库的动作数量。
        """
        return self.db.count(Action)

    def command(self, command_id):
        """
        读取驱动命令并把存储的正文解码为步骤定义。
        Args:
            command_id (str): 用于跟踪同一命令的唯一标识。
        Returns:
            Row 或 None: 包含 step 字段的命令记录，未找到时为空。
        """
        row = self.db.one(DriverCommand, DriverCommand.id == command_id)
        if row is not None:
            row["step"] = json.loads(row.pop("body"))
        return row

    def command_hashes(self, command_id):
        """
        从动作与命令记录中取出同一命令的内容摘要。
        Args:
            command_id (str): 用于跟踪同一命令的唯一标识。
        Returns:
            list[str]: 匹配命令标识的全部请求摘要。
        """
        return [record["payload_hash"] for record in self.db.command_hashes(command_id)]

    def attempted(self, step_id):
        """
        检查指定步骤是否已记录派发意图或实际动作。
        Args:
            step_id (str): 对应的工作流步骤标识。
        Returns:
            bool: 任一账本有对应记录时为 True。
        """
        return self.db.attempted(step_id)

    def start_command(self, command_id, payload_hash, step, now, fault):
        """
        设备调用前先持久化待执行命令，以便应答丢失或进程重启后核查。
        Args:
            command_id (str): 用于跟踪同一命令的唯一标识。
            payload_hash (str): 用于核对重复命令内容的步骤摘要。
            step (dict): 待派发的设备步骤定义。
            now (float): 当前虚拟时间，单位为秒。
            fault (str): 注入的模拟故障类型，空字符串表示无故障。
        Returns:
            None: 无返回值。
        """
        with self.db:
            self.db.add(
                DriverCommand,
                id=command_id,
                payload_hash=payload_hash,
                step_id=step["id"],
                started=now,
                body=encode(step),
                fault=fault,
                outcome="pending",
            )

    def mark_unknown(self, command_id):
        """
        将驱动命令的执行结果标为未知并提交事务。
        Args:
            command_id (str): 用于跟踪同一命令的唯一标识。
        Returns:
            None: 无返回值。
        """
        with self.db:
            self.db.change(
                DriverCommand, DriverCommand.id == command_id, outcome="unknown"
            )

    def complete(self, command, ended, result):
        """
        在同一事务中保存完成凭据并标记命令成功，无法序列化结果时标记为未知。
        Args:
            command (dict): 含命令标识、步骤及起始时间的派发记录。
            ended (float): 动作结束的虚拟时间，单位为秒。
            result (dict): 待保存的设备动作结果。
        Returns:
            None: 无返回值。
        """
        # Invalid callback data is an unknown outcome, never a reason to redispatch.
        try:
            serialized_result = encode(result)
            serialized_result.encode("utf-8")
        except (TypeError, ValueError, OverflowError, RecursionError):
            self.mark_unknown(command["id"])
            return
        with self.db:
            self.db.add(
                Action,
                id=command["id"],
                payload_hash=command["payload_hash"],
                step_id=command["step_id"],
                started=command["started"],
                ended=ended,
                fault=command["fault"],
                result=serialized_result,
            )
            self.db.change(
                DriverCommand, DriverCommand.id == command["id"], outcome="succeeded"
            )

    def status(self, now):
        """
        综合虚拟时间查询未知动作、忙碌状态和未完成命令。
        Args:
            now (float): 当前虚拟时间，单位为秒。
        Returns:
            tuple: 是否存在未知动作、是否仍有动作执行以及未完成命令列表。
        """
        unknown = self.db.one(Action, Action.fault == "unknown", columns=(Action.id,))
        busy = self.db.one(
            Action, Action.fault != "unknown", Action.ended > now, columns=(Action.id,)
        )
        return unknown is not None, busy is not None, self.db.unfinished_commands()

    def command_count(self):
        """
        合并动作和驱动命令记录后按命令标识去重计数。
        Args:
            无。
        Returns:
            int: 当前设备的唯一命令数量。
        """
        return self.db.command_count()

    def close(self):
        """
        关闭设备命令账本连接。
        Args:
            无。
        Returns:
            None: 无返回值。
        """
        self.db.close()
