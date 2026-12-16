"""Durable controller state and simulation event log."""

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from .database import Database


def encode(value):
    """
    按键排序并生成紧凑的 JSON 文本，拒绝非有限数值。
    Args:
        value (object): 可序列化为 JSON 的数据。
    Returns:
        str: 保留 Unicode 字符的 JSON 文本。
    """
    return json.dumps(
        value,
        sort_keys=True,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    )


def digest(value):
    """
    计算规范化 JSON 数据的 SHA-256 摘要。
    Args:
        value (object): 可序列化为 JSON 的数据。
    Returns:
        str: 用于比对数据内容的十六进制摘要。
    """
    return hashlib.sha256(encode(value).encode("utf-8")).hexdigest()


class DatabaseInUseError(RuntimeError):
    """The controller lock is held by another process or Store instance."""

    def __init__(self, path):
        """
        保存已被其他控制器占用的逻辑路径并构造异常消息。
        Args:
            path (str 或 Path): 用于区分数据库记录范围的逻辑路径。
        Returns:
            None: 无返回值。
        """
        self.path = Path(path)
        super().__init__(
            f"Another controller owns this simulation database: {self.path}"
        )


class Store:
    def __init__(self, path):
        """
        打开控制器数据表并尝试获取当前数据范围的独占锁。
        Args:
            path (str 或 Path): 用于区分数据库记录范围的逻辑路径。
        Returns:
            None: 无返回值。
        """
        self.path = Path(path).resolve()
        self.db = Database(
            path,
            (
                "meta",
                "runs",
                "steps",
                "plates",
                "commands",
                "locks",
                "alarms",
                "recovery_cases",
                "events",
            ),
        )
        try:
            if not self.db.execute(
                "SELECT GET_LOCK(SHA2(CONCAT(DATABASE(),@scope_id),256),0)"
            ).fetchone()[0]:
                raise DatabaseInUseError(self.path)
        except BaseException:
            self.close()
            raise

    def transaction(self):
        """
        获取用于管理事务的数据库对象。
        Args:
            无。
        Returns:
            Database: 进入上下文时开启事务、退出时提交或回滚的对象。
        """
        return self.db

    def move_plate(self, plate_id, location):
        """
        将样品板位置标记为已知，板位变化时将其排到新位置的队尾。
        Args:
            plate_id (str): 样品板唯一标识。
            location (str): 目标板位标识。
        Returns:
            None: 无返回值。
        """
        position = self.db.execute(
            "SELECT COALESCE(MAX(position_order),0)+1 FROM plates WHERE scope_id=@scope_id"
        ).fetchone()[0]
        self.db.execute(
            """UPDATE plates SET position_order=IF(location=%s,position_order,%s),
               location=%s,certainty='known' WHERE scope_id=@scope_id AND id=%s""",
            (location, position, location, plate_id),
        )

    def event(self, now, kind, subject, body=None):
        """
        按序号写入带虚拟时间和 UTC 时间的事件，阻塞时同步报警时间。
        Args:
            now (float): 当前虚拟时间，单位为秒。
            kind (str): 事件类型，blocked 表示命令阻塞。
            subject (str): 事件所涉及的批次、步骤、命令或工作站标识。
            body (dict 或 None): 事件详情，省略时写入空对象，默认为 None。
        Returns:
            None: 无返回值。
        """
        seq = self.db.execute(
            "SELECT COALESCE(MAX(seq),0)+1 FROM events WHERE scope_id=@scope_id"
        ).fetchone()[0]
        utc = datetime.now(timezone.utc).isoformat()
        self.db.execute(
            "INSERT INTO events VALUES(@scope_id,%s,%s,%s,%s,%s,%s)",
            (seq, utc, now, kind, subject, encode(body or {})),
        )
        if kind == "blocked":
            self.db.execute(
                "UPDATE alarms SET occurred_at=%s WHERE scope_id=@scope_id AND command_id=%s",
                (utc, body["command_id"]),
            )

    def meta(self, key, default=None):
        """
        读取并解码指定的元数据项。
        Args:
            key (str): 元数据名称。
            default (object): 项目不存在时的返回值，默认为 None。
        Returns:
            object: 已保存的 JSON 值，未找到时返回指定的默认值。
        """
        row = self.db.execute(
            "SELECT value FROM meta WHERE scope_id=@scope_id AND name=%s", (key,)
        ).fetchone()
        return json.loads(row[0]) if row else default

    def set_meta(self, key, value):
        """
        新增或覆盖当前数据范围内的元数据项。
        Args:
            key (str): 元数据名称。
            value (object): 待保存的可序列化 JSON 值。
        Returns:
            None: 无返回值。
        """
        self.db.execute(
            "INSERT INTO meta VALUES(@scope_id,%s,%s) AS new ON DUPLICATE KEY UPDATE value=new.value",
            (key, encode(value)),
        )

    def close(self):
        """
        关闭控制器数据库连接并释放随连接持有的锁。
        Args:
            无。
        Returns:
            None: 无返回值。
        """
        if self.db is not None:
            self.db.close()
            self.db = None
