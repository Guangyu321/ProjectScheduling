"""Durable controller state and simulation event log."""

from sqlalchemy import case
from .models import Meta, Plate, Alarm, Event
from datetime import datetime, timezone
import json
from pathlib import Path
from ..core.exceptions import LabFlowError
from ..core.serialization import digest, encode
from .database import Database


class DatabaseInUseError(RuntimeError, LabFlowError):
    """The controller lock is held by another process or Store instance."""

    def __init__(self, path, scope=None):
        """
        保存已被其他控制器占用的逻辑路径并构造异常消息。
        Args:
            path (str 或 Path): 用于区分数据库记录范围的逻辑路径。
            scope (str 或 None): 实际占用的数据范围标识，默认为 None。
        Returns:
            None: 无返回值。
        """
        self.path = Path(path)
        self.scope = scope
        super().__init__(
            f"Another controller owns this simulation database: {self.path}"
        )


class Store:
    def __init__(self, path, *, read_scope=None):
        """
        打开工作站账本，仅写入连接获取当前数据范围的独占锁。
        Args:
            path (str 或 Path): 用于区分数据库记录范围的逻辑路径。
            read_scope (str 或 None): 设置后以只读事务访问指定工作站，默认为 None。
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
            scope=read_scope,
            role="reader" if read_scope is not None else "controller",
        )
        try:
            if read_scope is not None:
                # Reuse the resolved station binding, never the writer connection or lock.
                return
            if not self.db.controller_lock():
                raise DatabaseInUseError(self.path, self.db.scope)
        except BaseException:
            self.close()
            raise

    @property
    def scope(self):
        """
        读取当前工作站账本使用的数据范围标识。
        Args:
            无。
        Returns:
            str: 数据库连接绑定的范围标识。
        """
        return self.db.scope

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
        position = self.db.maximum(Plate, Plate.position_order) + 1
        self.db.change(
            Plate,
            Plate.id == plate_id,
            position_order=case(
                (Plate.location == location, Plate.position_order), else_=position
            ),
            location=location,
            certainty="known",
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
        seq = self.db.maximum(Event, Event.seq) + 1
        utc = datetime.now(timezone.utc).isoformat()
        self.db.add(
            Event,
            seq=seq,
            utc=utc,
            sim_time=now,
            kind=kind,
            subject=subject,
            body=encode(body or {}),
        )
        if kind == "blocked":
            self.db.change(
                Alarm, Alarm.command_id == body["command_id"], occurred_at=utc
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
        row = self.db.one(Meta, Meta.name == key, columns=(Meta.value,))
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
        encoded = encode(value)
        self.db.upsert(Meta, dict(value=encoded), name=key, value=encoded)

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
