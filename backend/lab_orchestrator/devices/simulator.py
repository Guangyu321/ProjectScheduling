"""Persistent virtual devices; never connect to hardware."""

from pathlib import Path
import json
from ..persistence.database import Database
from ..persistence.storage import digest, encode


class Simulator:
    def __init__(self, path, faults=None):
        """
        打开持久化模拟账本，设置按步骤注入的故障。
        Args:
            path (str 或 Path): 用于区分数据库记录范围的逻辑路径。
            faults (dict 或 None): 步骤标识到 lost_ack 或 unknown 的映射，省略时不注入故障，默认为 None。
        Returns:
            None: 无返回值。
        """
        self._devices = {}
        self.path = Path(path).resolve()
        self.faults = dict(faults or {})
        if any(f not in ("lost_ack", "unknown") for f in self.faults.values()):
            raise ValueError("Unsupported simulated fault")
        self.db = Database(self.path, ("actions", "driver_commands"))

    def submit(self, command_id, step, now):
        """
        模拟一次设备动作并在应答前写入账本，相同命令只查询已有结果。
        Args:
            command_id (str): 用于跟踪同一次执行的命令标识。
            step (dict): 包含设备、样品板和动作参数的步骤定义。
            now (float): 当前虚拟时间，单位为秒。
        Returns:
            dict: 命令状态为 running、succeeded 或 unknown，成功时附带结束时间和结果。
        """
        prior = self.db.execute(
            "SELECT payload_hash FROM actions WHERE scope_id=@scope_id AND id=%s",
            (command_id,),
        ).fetchone()
        if prior:
            if prior[0] != digest(step):
                raise ValueError("Command id payload conflict")
            return self.query(command_id, now)
        prior_attempt = self.db.execute(
            "SELECT 1 FROM actions WHERE scope_id=@scope_id AND step_id=%s",
            (step["id"],),
        ).fetchone()
        fault = "" if prior_attempt else self.faults.get(step["id"], "")
        # The compatibility entrypoint shares the device-local simulation model.
        # Import here to avoid a cycle with DriverAdapter's legacy ledger reuse.
        from .driver.registry import create_device_for_step

        device = self._devices.get(step["device_id"])
        if device is None:
            device = create_device_for_step(step)
            try:
                if device.init_driver(device.device_name) is not True:
                    raise RuntimeError("Simulated device initialization failed")
            except BaseException:
                device.close()
                raise
            self._devices[step["device_id"]] = device
        evidence = device.simulate_task(
            {
                "command_id": command_id,
                "device_name": step["device_id"],
                "step": step,
                "now": now,
            }
        )
        result = evidence["result"]
        with self.db:
            self.db.execute(
                "INSERT INTO actions VALUES(@scope_id,%s,%s,%s,%s,%s,%s,%s)",
                (
                    command_id,
                    digest(step),
                    step["id"],
                    now,
                    evidence["ended"],
                    fault,
                    encode(result),
                ),
            )
        if fault in ("lost_ack", "unknown"):
            raise TimeoutError("Simulated acknowledgement loss")
        return {"state": "running"}

    def query(self, command_id, now):
        """
        按虚拟时间和故障设置查询模拟动作的结果。
        Args:
            command_id (str): 用于跟踪同一次执行的命令标识。
            now (float): 当前虚拟时间，单位为秒。
        Returns:
            dict: 命令状态为 running、succeeded 或 unknown，成功时附带结束时间和结果。
        """
        row = self.db.execute(
            "SELECT * FROM actions WHERE scope_id=@scope_id AND id=%s", (command_id,)
        ).fetchone()
        if row is None or row["fault"] == "unknown":
            return {"state": "unknown"}
        if now < row["ended"]:
            return {"state": "running"}
        return {
            "state": "succeeded",
            "ended": row["ended"],
            "result": json.loads(row["result"]),
        }

    def describe(self):
        """
        描述持久化模拟器支持的操作。
        Args:
            无。
        Returns:
            dict: 模拟模式、查询、去重及控制能力标志。
        """
        return {
            "name": "Persistent simulation driver",
            "simulation_only": True,
            "supports_query": True,
            "supports_dedup": True,
            "supports_pause": False,
            "supports_stop": False,
            "supports_position_feedback": True,
        }

    def health(self):
        """
        检查模拟账本连接是否存在。
        Args:
            无。
        Returns:
            dict: 模拟模式和在线标志。
        """
        return {"online": self.db is not None, "mode": "simulation"}

    def execution_count(self):
        """
        统计当前模拟账本中的动作记录。
        Args:
            无。
        Returns:
            int: 已记录的动作总数。
        """
        return self.db.execute(
            "SELECT COUNT(*) FROM actions WHERE scope_id=@scope_id"
        ).fetchone()[0]

    def close(self):
        """
        关闭已缓存的模拟设备和账本连接。
        Args:
            无。
        Returns:
            None: 无返回值。
        """
        for device in getattr(self, "_devices", {}).values():
            device.close()
        self._devices = {}
        if self.db is not None:
            self.db.close()
            self.db = None
