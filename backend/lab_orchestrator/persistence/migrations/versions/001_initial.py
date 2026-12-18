"""创建空库的 17 张业务表。固定基线，不能引用后续版本的 ORM 模型。"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "001"
down_revision = None


def baseline():
    """
    构建初始迁移版本所需的表、字段及主键定义。
    Args:
        无。
    Returns:
        MetaData: 初始数据库结构的 SQLAlchemy 元数据。
    """
    metadata = sa.MetaData()
    sa.Table(
        "meta",
        metadata,
        sa.Column("scope_id", sa.CHAR(64)),
        sa.Column("name", sa.String(200)),
        sa.Column("value", mysql.LONGTEXT, nullable=False),
        sa.PrimaryKeyConstraint("scope_id", "name"),
        **dict(
            mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_bin"
        ),
    )
    sa.Table(
        "runs",
        metadata,
        sa.Column("scope_id", sa.CHAR(64)),
        sa.Column("id", sa.String(64)),
        sa.Column("request_key", sa.Text, nullable=False),
        sa.Column("payload_hash", sa.CHAR(64), nullable=False),
        sa.Column("body", mysql.LONGTEXT, nullable=False),
        sa.Column("state", sa.String(32), nullable=False),
        sa.PrimaryKeyConstraint("scope_id", "id"),
        sa.UniqueConstraint("scope_id", name="scope_id"),
        **dict(
            mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_bin"
        ),
    )
    sa.Table(
        "steps",
        metadata,
        sa.Column("scope_id", sa.CHAR(64)),
        sa.Column("id", sa.String(512)),
        sa.Column("run_id", sa.String(64), nullable=False),
        sa.Column("body", mysql.LONGTEXT, nullable=False),
        sa.Column("state", sa.String(32), nullable=False),
        sa.PrimaryKeyConstraint("scope_id", "id"),
        sa.ForeignKeyConstraint(["scope_id", "run_id"], ["runs.scope_id", "runs.id"]),
        **dict(
            mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_bin"
        ),
    )
    sa.Table(
        "plates",
        metadata,
        sa.Column("scope_id", sa.CHAR(64)),
        sa.Column("id", sa.String(512)),
        sa.Column("location", sa.String(512), nullable=False),
        sa.Column("certainty", sa.String(32), nullable=False),
        sa.Column("position_order", sa.Integer, nullable=False),
        sa.PrimaryKeyConstraint("scope_id", "id"),
        sa.Index("scope_id", "scope_id", "location", "position_order"),
        **dict(
            mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_bin"
        ),
    )
    sa.Table(
        "commands",
        metadata,
        sa.Column("scope_id", sa.CHAR(64)),
        sa.Column("id", sa.String(64)),
        sa.Column("step_id", sa.String(512), nullable=False),
        sa.Column("state", sa.String(32), nullable=False),
        sa.Column("started", mysql.DOUBLE, nullable=False),
        sa.Column("ended", mysql.DOUBLE),
        sa.Column("resources", mysql.LONGTEXT, nullable=False),
        sa.Column("result", mysql.LONGTEXT),
        sa.Column("attempt", sa.Integer, nullable=False),
        sa.Column(
            "live",
            mysql.TINYINT,
            sa.Computed(
                sa.func.IF(
                    sa.column("state").in_(("succeeded", "not_started", "cancelled")),
                    sa.null(),
                    1,
                ),
                persisted=True,
            ),
            info={"invisible": True},
        ),
        sa.PrimaryKeyConstraint("scope_id", "id"),
        sa.UniqueConstraint("scope_id", "step_id", "attempt", name="scope_id"),
        sa.UniqueConstraint("scope_id", "step_id", "live", name="scope_id_2"),
        sa.ForeignKeyConstraint(
            ["scope_id", "step_id"], ["steps.scope_id", "steps.id"]
        ),
        **dict(
            mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_bin"
        ),
    )
    sa.Table(
        "locks",
        metadata,
        sa.Column("scope_id", sa.CHAR(64)),
        sa.Column("resource", sa.String(512)),
        sa.Column("command_id", sa.String(64), nullable=False),
        sa.PrimaryKeyConstraint("scope_id", "resource"),
        sa.ForeignKeyConstraint(
            ["scope_id", "command_id"], ["commands.scope_id", "commands.id"]
        ),
        **dict(
            mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_bin"
        ),
    )
    sa.Table(
        "alarms",
        metadata,
        sa.Column("scope_id", sa.CHAR(64)),
        sa.Column("command_id", sa.String(64)),
        sa.Column("reason", sa.Text, nullable=False),
        sa.Column("state", sa.String(32), nullable=False),
        sa.Column("occurred_at", sa.String(40), nullable=False),
        sa.PrimaryKeyConstraint("scope_id", "command_id"),
        sa.Index("scope_id", "scope_id", "state", "occurred_at"),
        sa.ForeignKeyConstraint(
            ["scope_id", "command_id"], ["commands.scope_id", "commands.id"]
        ),
        **dict(
            mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_bin"
        ),
    )
    sa.Table(
        "recovery_cases",
        metadata,
        sa.Column("scope_id", sa.CHAR(64)),
        sa.Column("command_id", sa.String(64)),
        sa.Column("state", sa.String(32), nullable=False),
        sa.Column("decision", sa.String(64)),
        sa.Column("actor", sa.String(100)),
        sa.Column("reason", sa.Text, nullable=False),
        sa.Column("evidence", mysql.LONGTEXT, nullable=False),
        sa.PrimaryKeyConstraint("scope_id", "command_id"),
        sa.ForeignKeyConstraint(
            ["scope_id", "command_id"], ["commands.scope_id", "commands.id"]
        ),
        **dict(
            mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_bin"
        ),
    )
    sa.Table(
        "events",
        metadata,
        sa.Column("scope_id", sa.CHAR(64)),
        sa.Column("seq", sa.BigInteger),
        sa.Column("utc", sa.String(40), nullable=False),
        sa.Column("sim_time", mysql.DOUBLE, nullable=False),
        sa.Column("kind", sa.String(80), nullable=False),
        sa.Column("subject", sa.Text, nullable=False),
        sa.Column("body", mysql.LONGTEXT, nullable=False),
        sa.PrimaryKeyConstraint("scope_id", "seq"),
        sa.Index("scope_id", "scope_id", "utc"),
        **dict(
            mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_bin"
        ),
    )
    sa.Table(
        "routes",
        metadata,
        sa.Column("scope_id", sa.CHAR(64)),
        sa.Column("id", sa.String(128)),
        sa.Column("device_id", sa.String(512), nullable=False),
        sa.Column("payload_hash", sa.CHAR(64), nullable=False),
        sa.PrimaryKeyConstraint("scope_id", "id"),
        **dict(
            mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_bin"
        ),
    )
    sa.Table(
        "actions",
        metadata,
        sa.Column("scope_id", sa.CHAR(64)),
        sa.Column("id", sa.String(128)),
        sa.Column("payload_hash", sa.CHAR(64), nullable=False),
        sa.Column("step_id", sa.String(512), nullable=False),
        sa.Column("started", mysql.DOUBLE, nullable=False),
        sa.Column("ended", mysql.DOUBLE, nullable=False),
        sa.Column("fault", sa.String(32), nullable=False),
        sa.Column("result", mysql.LONGTEXT, nullable=False),
        sa.PrimaryKeyConstraint("scope_id", "id"),
        sa.Index("scope_id", "scope_id", "step_id"),
        **dict(
            mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_bin"
        ),
    )
    sa.Table(
        "driver_commands",
        metadata,
        sa.Column("scope_id", sa.CHAR(64)),
        sa.Column("id", sa.String(128)),
        sa.Column("payload_hash", sa.CHAR(64), nullable=False),
        sa.Column("step_id", sa.String(512), nullable=False),
        sa.Column("started", mysql.DOUBLE, nullable=False),
        sa.Column("body", mysql.LONGTEXT, nullable=False),
        sa.Column("fault", sa.String(32), nullable=False),
        sa.Column("outcome", sa.String(32), nullable=False),
        sa.PrimaryKeyConstraint("scope_id", "id"),
        sa.Index("scope_id", "scope_id", "step_id"),
        **dict(
            mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_bin"
        ),
    )
    sa.Table(
        "batches",
        metadata,
        sa.Column("scope_id", sa.CHAR(64)),
        sa.Column("session_id", sa.String(64)),
        sa.Column("runtime_id", sa.CHAR(64), nullable=False),
        sa.Column("run_id", sa.String(64), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("key_hash", sa.CHAR(64), nullable=False),
        sa.Column("state", sa.String(32), nullable=False),
        sa.Column("body", mysql.LONGTEXT, nullable=False),
        sa.PrimaryKeyConstraint("scope_id", "session_id"),
        sa.UniqueConstraint("runtime_id", name="runtime_id"),
        sa.UniqueConstraint("scope_id", "key_hash", name="scope_id"),
        sa.Index("scope_id_2", "scope_id", "created_at"),
        **dict(
            mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_bin"
        ),
    )
    sa.Table(
        "devices",
        metadata,
        sa.Column("scope_id", sa.CHAR(64)),
        sa.Column("id", sa.String(512)),
        sa.Column("ordinal", sa.Integer, nullable=False),
        sa.Column("body", mysql.LONGTEXT, nullable=False),
        sa.PrimaryKeyConstraint("scope_id", "id"),
        **dict(
            mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_bin"
        ),
    )
    sa.Table(
        "templates",
        metadata,
        sa.Column("scope_id", sa.CHAR(64)),
        sa.Column("id", sa.String(512)),
        sa.Column("version", sa.BigInteger),
        sa.Column("body", mysql.LONGTEXT, nullable=False),
        sa.PrimaryKeyConstraint("scope_id", "id", "version"),
        **dict(
            mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_bin"
        ),
    )
    sa.Table(
        "simulations",
        metadata,
        sa.Column("scope_id", sa.CHAR(64)),
        sa.Column("id", sa.String(512)),
        sa.Column("version", sa.BigInteger),
        sa.Column("body", mysql.LONGTEXT, nullable=False),
        sa.PrimaryKeyConstraint("scope_id", "id", "version"),
        **dict(
            mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_bin"
        ),
    )
    sa.Table(
        "composer_actions",
        metadata,
        sa.Column("seq", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("scope_id", sa.CHAR(64), nullable=False),
        sa.Column("utc", sa.String(40), nullable=False),
        sa.Column("actor", sa.String(100), nullable=False),
        sa.Column("operation", sa.String(40), nullable=False),
        sa.Column("body", mysql.LONGTEXT, nullable=False),
        sa.Index("scope_id", "scope_id", "seq"),
        **dict(
            mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_bin"
        ),
    )

    return metadata


def upgrade():
    """
    创建缺失的基础表并检查现有表的列名和主键是否兼容。
    Args:
        无。
    Returns:
        None: 无返回值。
    """
    bind = op.get_bind()
    schema = baseline()
    schema.create_all(bind, checkfirst=True)
    inspector = sa.inspect(bind)
    for table in schema.sorted_tables:
        existing = {c["name"] for c in inspector.get_columns(table.name)}
        missing = set(table.c.keys()) - existing
        if missing or inspector.get_pk_constraint(table.name)[
            "constrained_columns"
        ] != list(table.primary_key.columns.keys()):
            raise RuntimeError(f"表 {table.name} 缺列或主键不符 {sorted(missing)}")


def downgrade():
    """
    拒绝自动删除基础表，避免降级时丢失业务数据。
    Args:
        无。
    Returns:
        NoReturn: 始终抛出 RuntimeError。
    """
    raise RuntimeError("不支持自动删除基础表")
