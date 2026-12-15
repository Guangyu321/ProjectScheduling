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
    path = Path(os.getenv("LABFLOW_MYSQL_CONFIG", PROJECT_ROOT / ".runtime/mysql.json"))
    settings = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
    defaults = dict(host="127.0.0.1", port=3306, database="labflow", user="labflow", password="")
    result = {k: os.getenv("LABFLOW_MYSQL_" + k.upper(), settings.get(k, v)) for k, v in defaults.items()}
    result["port"] = int(result["port"])
    if not 1 <= result["port"] <= 65535:
        raise ValueError("MySQL 端口应在 1 到 65535 之间")
    if any(not isinstance(result[k], str) or not result[k].strip() for k in ("host", "database", "user")):
        raise ValueError("请填写 MySQL 地址、库名和用户名")
    return result


def namespace(path):
    """Derive a stable MySQL scope from a logical path, without creating files."""
    return sha256(os.path.normcase(str(Path(path).resolve())).encode()).hexdigest()


@lru_cache
def definitions():
    schema = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")
    return {sql.split()[5]: sql.strip() + " ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin"
            for sql in schema.split(";") if sql.strip()}


@lru_cache
def initialize(host, port, database, user, password):
    """Create the tables before opening the first connection for this configuration."""
    with pymysql.connect(host=host, port=port, database=database, user=user, password=password,
                         charset="utf8mb4", connect_timeout=5) as conn:
        with conn.cursor() as cursor:
            for statement in definitions().values():
                cursor.execute(statement)


class Row(dict):
    def __getitem__(self, key):
        if isinstance(key, int):
            return tuple(self.values())[key]
        return super().__getitem__(key)


class Cursor(pymysql.cursors.DictCursor):
    dict_type = Row

    def _conv_row(self, row):
        result = super()._conv_row(row)
        if result is not None:
            result.pop("scope_id", None)
        return result


_preview = ContextVar("preview", default=False)


@contextmanager
def preview_tables():
    token = _preview.set(True)
    try:
        yield
    finally:
        _preview.reset(token)


class Database:
    """One connection per ledger. @scope_id is fixed for its entire lifetime."""

    def __init__(self, path, tables=()):
        settings = config()
        initialize(**settings)
        self.scope = namespace(path)
        self.conn = pymysql.connect(**settings, charset="utf8mb4", autocommit=True,
                                    cursorclass=Cursor, connect_timeout=5, read_timeout=25, write_timeout=25)
        try:
            self.execute("SET @scope_id=%s", (self.scope,))
            if _preview.get():
                for table in tables:
                    # MySQL temporary tables cannot have foreign keys.
                    ddl = definitions()[table].replace("CREATE TABLE IF NOT EXISTS", "CREATE TEMPORARY TABLE")
                    self.execute(re.sub(r",\s*FOREIGN KEY[^\n]+", "", ddl))
        except BaseException:
            self.close()
            raise

    def execute(self, sql, args=()):
        cursor = self.conn.cursor()
        cursor.execute(sql, args)
        return cursor

    def executemany(self, sql, args):
        with self.conn.cursor() as cursor:
            cursor.executemany(sql, args)

    def __enter__(self):
        self.conn.begin()
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            self.conn.commit()
        else:
            self.conn.rollback()

    def close(self):
        if self.conn.open:
            self.conn.close()
