"""只在独占的在线连接上运行，确保迁移锁覆盖整个版本链。"""

from alembic import context
from lab_orchestrator.persistence.connections import engine_for
from lab_orchestrator.core.config import mysql_config
from lab_orchestrator.persistence.migration import prepare
from lab_orchestrator.persistence.models import Base


def run(connection):
    """
    配置 Alembic 上下文，在指定连接上取得迁移锁并运行版本脚本。
    Args:
        connection (Connection): 独占的 SQLAlchemy 数据库连接。
    Returns:
        None: 无返回值。
    """
    prepare(connection)
    context.configure(
        connection=connection,
        target_metadata=Base.metadata,
        transaction_per_migration=True,
    )
    with context.begin_transaction():
        context.run_migrations()


connection = context.config.attributes.get("connection")
if connection is not None:
    run(connection)
else:
    with engine_for(**mysql_config(), migration=True).connect() as conn:
        run(conn)
