"""启动升级和 Alembic CLI 共用迁移锁及版本链。"""

from pathlib import Path
from threading import Lock

import sqlalchemy as sa
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.schema import CreateColumn
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from alembic.util import CommandError

from ..core.exceptions import LabFlowError

DIRECTORY = Path(__file__).with_name("migrations")


class MigrationError(RuntimeError, LabFlowError):
    pass


@compiles(CreateColumn, "mysql")
def mysql_column(element, compiler, **kw):
    """
    编译 MySQL 列定义，为标记为隐藏的列保留 INVISIBLE 属性。
    Args:
        element (CreateColumn): 需要编译的建列对象。
        compiler (DDLCompiler): MySQL 数据定义语句编译器。
        **kw (dict): 传给默认列编译器的关键字参数。
    Returns:
        str 或 None: 生成的列定义或编译器的原始空结果。
    """
    definition = compiler.visit_create_column(element, **kw)
    if element.element.info.get("invisible"):
        return definition + " INVISIBLE"
    return definition


def prepare(connection):
    """
    尝试在 15 秒内获取数据库迁移锁，失败时终止升级。
    Args:
        connection (Connection): 独占的 SQLAlchemy 数据库连接。
    Returns:
        None: 无返回值。
    """
    lock = sa.func.sha2(sa.func.concat("labflow:migrate:", sa.func.database()), 256)
    if connection.scalar(sa.select(sa.func.get_lock(lock, 15))) != 1:
        raise MigrationError("未取得数据库迁移锁，请检查其他升级进程")
    connection.commit()


# Alembic 的 context/op 代理在进程内共享，命名锁只负责跨进程的同库升级。
_migration_lock = Lock()


def migrate(connection):
    """
    在进程内串行执行 Alembic 升级，失败时保留异常原因。
    Args:
        connection (Connection): 独占的 SQLAlchemy 数据库连接。
    Returns:
        str 或 None: 当前版本链的最新修订标识。
    """
    config = Config()
    config.set_main_option("script_location", str(DIRECTORY).replace("%", "%%"))
    config.attributes["connection"] = connection
    try:
        with _migration_lock:
            command.upgrade(config, "head")
        return ScriptDirectory.from_config(config).get_current_head()
    except (CommandError, sa.exc.SQLAlchemyError, RuntimeError) as exc:
        raise MigrationError(
            f"数据库升级失败，请检查版本、权限和表结构。{exc}"
        ) from exc
