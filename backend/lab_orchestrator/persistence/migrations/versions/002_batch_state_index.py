"""批次状态索引。处理已提交 DDL、未写入版本的中断场景。"""

from alembic import op
import sqlalchemy as sa

revision = "002"
down_revision = "001"
NAME = "idx_batches_state_time"
COLUMNS = ["scope_id", "state", "created_at"]


def upgrade():
    """
    为批次表创建状态查询索引，已有同名索引时核对定义。
    Args:
        无。
    Returns:
        None: 无返回值。
    """
    stats = sa.table(
        "STATISTICS",
        *(
            sa.column(name)
            for name in (
                "COLUMN_NAME",
                "SUB_PART",
                "NON_UNIQUE",
                "COLLATION",
                "IS_VISIBLE",
                "TABLE_SCHEMA",
                "TABLE_NAME",
                "INDEX_NAME",
                "SEQ_IN_INDEX",
            )
        ),
        schema="information_schema",
    )
    c = stats.c
    stmt = (
        sa.select(c.COLUMN_NAME, c.SUB_PART, c.NON_UNIQUE, c.COLLATION, c.IS_VISIBLE)
        .where(
            c.TABLE_SCHEMA == sa.func.database(),
            c.TABLE_NAME == "batches",
            c.INDEX_NAME == NAME,
        )
        .order_by(c.SEQ_IN_INDEX)
    )
    rows = op.get_bind().execute(stmt).all()
    if not rows:
        op.create_index(NAME, "batches", COLUMNS)
    elif rows != [(name, None, 1, "A", "YES") for name in COLUMNS]:
        raise RuntimeError(f"{NAME} 已存在且定义不符，请核对索引")


def downgrade():
    """
    移除本次迁移为批次表增加的状态查询索引。
    Args:
        无。
    Returns:
        None: 无返回值。
    """
    op.drop_index(NAME, table_name="batches")
