"""MySQL connections, single-writer namespaces and transaction boundaries."""

from contextlib import closing, contextmanager
from contextvars import ContextVar
from functools import lru_cache
from hashlib import sha256
import os
from pathlib import Path

import sqlalchemy as sa
from .models import Base, Batch, Meta
from .ledger import Ledger
from ..core.config import mysql_config as config
from .connections import LedgerSession, engine_for
from .migration import migrate

# 绑定只作用于当前工作站的控制线程，独立目录和预演继续沿用原有隔离规则。
_station = ContextVar("station", default=None)


def namespace(path):
    """
    为默认站点下的账本按站点标识和相对路径生成摘要，独立目录使用绝对路径。
    Args:
        path (str 或 Path): 区分账本数据范围的逻辑路径。
    Returns:
        str: 用于数据隔离的 SHA-256 十六进制摘要。
    """
    absolute = Path(path).resolve()
    key = os.path.normcase(str(absolute))
    binding = _station.get()
    if binding is not None:
        directory, station_key = binding
        if absolute.is_relative_to(directory):
            relative = absolute.relative_to(directory)
            key = f"labflow/{station_key}/{relative.as_posix()}"
    return sha256(key.encode()).hexdigest()


def bind_station(directory, station_id):
    """
    将当前上下文的默认数据目录绑定到稳定站点标识，不查找或迁入其他目录的账本。
    Args:
        directory (str 或 Path): 工作站数据的逻辑根目录。
        station_id (str): 配置文件中的非空工作站标识。
    Returns:
        None: 无返回值。
    """
    if not isinstance(station_id, str) or not station_id.strip():
        raise ValueError("station_id required")
    station_key = sha256(("labflow/station/" + station_id).encode()).hexdigest()
    _station.set((Path(directory).resolve(), station_key))


def provision(settings):
    """
    显式初始化时仅在 MySQL 报告库不存在时建库，随后执行 Alembic 迁移。
    Args:
        settings (dict): 包含主机、端口、库名和认证信息的 MySQL 连接配置。
    Returns:
        str 或 None: 迁移脚本的当前目标版本。
    """
    try:
        with engine_for(**settings).connect():
            pass
    except sa.exc.OperationalError as error:
        # 1049 表示指定库不存在。认证失败、连接错误等不得触发建库。
        if error.orig.args[:1] != (1049,):
            raise
        server = dict(settings, database=None)
        with engine_for(**server).begin() as conn:
            conn.execute(
                sa.schema.CreateSchema(settings["database"], if_not_exists=True)
            )
    return initialize(**settings)


@lru_cache
def initialize(host, port, database, user, password):
    """
    首次使用一组连接参数时执行迁移，失败结果不会进入缓存。
    Args:
        host (str): MySQL 服务地址。
        port (int): MySQL 服务的监听端口。
        database (str): 目标数据库名称。
        user (str): 数据库用户名。
        password (str): 数据库连接密码。
    Returns:
        str 或 None: 迁移脚本的当前目标版本。
    """
    settings = dict(
        host=host, port=port, database=database, user=user, password=password
    )
    with closing(LedgerSession(settings, "migration")) as session:
        return migrate(session.connection)


_preview = ContextVar("preview", default=False)


@contextmanager
def preview_tables():
    """
    在当前上下文启用预演临时表，退出时恢复原设置。
    Args:
        无。
    Returns:
        ContextManager: 进入后启用临时表模式的上下文管理器。
    """
    token = _preview.set(True)
    try:
        yield
    finally:
        _preview.reset(token)


class Database(Ledger):
    """每个账本固定一个范围和物理连接。"""

    def __init__(self, path, tables=(), *, scope=None, role="utility"):
        """
        为指定数据范围打开独占数据库连接，预演时创建所需的临时表和索引。
        Args:
            path (str 或 Path): 区分账本数据范围的逻辑路径。
            tables (Iterable[str]): 预演连接需要的临时表名，默认为 ()。
            scope (str 或 None): 显式账本范围，省略时按逻辑路径计算，默认为 None。
            role (str): 账本的连接角色，用于区分权限和统计用途，默认为 'utility'。
        Returns:
            None: 无返回值。
        """
        settings = config()
        initialize(**settings)
        self.scope = scope if scope is not None else namespace(path)
        super().__init__(settings, "preview" if _preview.get() else role)
        try:
            if _preview.get():
                # 临时表遮蔽同名正式表，不能携带外键，也不能按名称检查是否存在。
                metadata = sa.MetaData()
                for name in tables:
                    table = Base.metadata.tables[name].to_metadata(metadata)
                    table._prefixes = ["TEMPORARY"]
                    self._execute(
                        sa.schema.CreateTable(table, include_foreign_key_constraints=[])
                    )
                    for index in table.indexes:
                        self._execute(sa.schema.CreateIndex(index))
        except BaseException:
            self.close()
            raise

    def controller_lock(self):
        """
        尝试立即取得当前库和账本范围对应的 MySQL 控制器锁。
        Args:
            无。
        Returns:
            bool: 成功持有命名锁时为 True。
        """
        key = sa.func.sha2(sa.func.concat(sa.func.database(), self.scope), 256)
        return self.scalar(sa.select(sa.func.get_lock(key, 0))) == 1

    def listener(self, scope):
        """
        查询指定工作站保存的 HTTP 监听记录。
        Args:
            scope (str): 目标工作站的账本范围标识。
        Returns:
            str 或 None: 监听配置的 JSON 文本，未登记时为空。
        """
        return self.scalar(
            sa.select(Meta.value).where(
                Meta.scope_id == scope, Meta.name == "http_listener"
            )
        )

    def check(self):
        """
        用临时表验证建表和增删改权限并统计库内批次总量。
        Args:
            无。
        Returns:
            tuple: MySQL 版本字符串和全库批次数。
        """
        table = sa.Table(
            "labflow_check",
            sa.MetaData(),
            sa.Column("id", sa.Integer, primary_key=True, autoincrement=False),
            prefixes=["TEMPORARY"],
        )
        self._execute(sa.schema.CreateTable(table))
        with self:
            self._execute(table.insert().values(id=1))
            self._execute(table.update().where(table.c.id == 1).values(id=2))
            self._execute(table.delete().where(table.c.id == 2))
        return self.scalar(sa.select(sa.func.version())), self.scalar(
            sa.select(sa.func.count()).select_from(Batch)
        )
