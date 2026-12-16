"""MySQL connections, single-writer namespaces and transaction boundaries."""

from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from hashlib import sha256
import json
import os
import re
from pathlib import Path

import pymysql
from ..paths import PROJECT_ROOT


def config():
    """
    按环境变量、配置文件、默认值的优先级读取并校验 MySQL 连接参数。
    Args:
        无。
    Returns:
        dict: 主机、端口、库名、用户名和密码。
    """
    # path = Path(os.getenv("LABFLOW_MYSQL_CONFIG", PROJECT_ROOT / ".runtime/mysql.json"))
    path = Path(os.getenv("LABFLOW_MYSQL_CONFIG", PROJECT_ROOT / "backend/mysql.json"))
    settings = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
    defaults = dict(
        host="127.0.0.1", port=3306, database="labflow", user="labflow", password=""
    )
    result = {
        k: os.getenv("LABFLOW_MYSQL_" + k.upper(), settings.get(k, v))
        for k, v in defaults.items()
    }
    result["port"] = int(result["port"])
    if not 1 <= result["port"] <= 65535:
        raise ValueError("MySQL 端口应在 1 到 65535 之间")
    if any(
        not isinstance(result[k], str) or not result[k].strip()
        for k in ("host", "database", "user")
    ):
        raise ValueError("请填写 MySQL 地址、库名和用户名")
    return result


def namespace(path):
    """
    将规范化的逻辑路径转换为稳定的数据范围标识，无需创建文件。
    Args:
        path (str 或 Path): 用于区分数据库记录范围的逻辑路径。
    Returns:
        str: 绝对路径的 SHA-256 十六进制摘要。
    """
    return sha256(os.path.normcase(str(Path(path).resolve())).encode()).hexdigest()


@lru_cache
def definitions():
    """
    读取建表脚本并为每张表附加存储引擎和字符集选项。
    Args:
        无。
    Returns:
        dict: 以表名为键的 MySQL 建表语句。
    """
    schema = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")
    return {
        sql.split()[5]: sql.strip()
        + " ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin"
        for sql in schema.split(";")
        if sql.strip()
    }


@lru_cache
def initialize(host, port, database, user, password):
    """
    首次使用一组连接配置时在目标数据库中初始化表结构。
    Args:
        host (str): MySQL 主机地址。
        port (int): MySQL 服务端口。
        database (str): 目标数据库名称。
        user (str): 数据库用户名。
        password (str): 数据库连接密码。
    Returns:
        None: 无返回值。
    """
    with pymysql.connect(
        host=host,
        port=port,
        database=database,
        user=user,
        password=password,
        charset="utf8mb4",
        connect_timeout=5,
    ) as conn:
        with conn.cursor() as cursor:
            for statement in definitions().values():
                cursor.execute(statement)


class Row(dict):
    def __getitem__(self, key):
        """
        按列名或列序号读取当前行中的值。
        Args:
            key (str 或 int): 列名或从 0 开始的列序号。
        Returns:
            object: 指定列的原始字段值。
        """
        if isinstance(key, int):
            return tuple(self.values())[key]
        return super().__getitem__(key)


class Cursor(pymysql.cursors.DictCursor):
    dict_type = Row

    def _conv_row(self, row):
        """
        将查询行转换为字典并移除内部数据范围字段。
        Args:
            row (tuple 或 None): 数据库游标返回的原始行。
        Returns:
            Row 或 None: 去掉 scope_id 的记录，没有数据时为 None。
        """
        result = super()._conv_row(row)
        if result is not None:
            result.pop("scope_id", None)
        return result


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


class Database:
    """One connection per ledger. @scope_id is fixed for its entire lifetime."""

    def __init__(self, path, tables=()):
        """
        打开固定数据范围的 MySQL 连接，在预演模式下创建指定临时表。
        Args:
            path (str 或 Path): 用于区分数据库记录范围的逻辑路径。
            tables (Iterable[str]): 预演时需要创建的临时表名，默认为 ()。
        Returns:
            None: 无返回值。
        """
        settings = config()
        initialize(**settings)
        self.scope = namespace(path)
        self.conn = pymysql.connect(
            **settings,
            charset="utf8mb4",
            autocommit=True,
            cursorclass=Cursor,
            connect_timeout=5,
            read_timeout=25,
            write_timeout=25
        )
        try:
            self.execute("SET @scope_id=%s", (self.scope,))
            if _preview.get():
                for table in tables:
                    # MySQL temporary tables cannot have foreign keys.
                    ddl = definitions()[table].replace(
                        "CREATE TABLE IF NOT EXISTS", "CREATE TEMPORARY TABLE"
                    )
                    self.execute(re.sub(r",\s*FOREIGN KEY[^\n]+", "", ddl))
        except BaseException:
            self.close()
            raise

    def execute(self, sql, args=()):
        """
        执行单条参数化 SQL 语句。
        Args:
            sql (str): 含参数占位符的 SQL 语句。
            args (tuple、list 或 dict): 与 SQL 占位符对应的参数，默认为 ()。
        Returns:
            Cursor: 执行完成后可用于读取结果的游标。
        """
        cursor = self.conn.cursor()
        cursor.execute(sql, args)
        return cursor

    def executemany(self, sql, args):
        """
        使用多组参数批量执行 SQL 并关闭游标。
        Args:
            sql (str): 含参数占位符的 SQL 语句。
            args (Iterable): 每次执行所需的参数序列或映射集合。
        Returns:
            None: 无返回值。
        """
        with self.conn.cursor() as cursor:
            cursor.executemany(sql, args)

    def __enter__(self):
        """
        开启数据库事务。
        Args:
            无。
        Returns:
            Database: 已开启事务的当前连接包装对象。
        """
        self.conn.begin()
        return self

    def __exit__(self, exc_type, exc, tb):
        """
        根据上下文退出时是否出现异常提交或回滚事务。
        Args:
            exc_type (type 或 None): 异常类型，正常退出时为空。
            exc (BaseException 或 None): 捕获的异常实例。
            tb (TracebackType 或 None): 异常发生时的调用栈。
        Returns:
            None: 无返回值。
        """
        if exc_type is None:
            self.conn.commit()
        else:
            self.conn.rollback()

    def close(self):
        """
        关闭仍处于打开状态的 MySQL 连接。
        Args:
            无。
        Returns:
            None: 无返回值。
        """
        if self.conn.open:
            self.conn.close()
