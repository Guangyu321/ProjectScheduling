"""MySQL 账本映射。所有业务表通过 scope_id 隔离。"""

import sqlalchemy as sa
from sqlalchemy.dialects import mysql
from sqlalchemy.orm import DeclarativeBase, mapped_column


class Base(DeclarativeBase):
    pass


class Meta(Base):
    __tablename__ = "meta"
    scope_id = mapped_column(sa.CHAR(64))
    name = mapped_column(sa.String(200))
    value = mapped_column(mysql.LONGTEXT, nullable=False)
    __table_args__ = (
        sa.PrimaryKeyConstraint("scope_id", "name"),
        dict(
            mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_bin"
        ),
    )


class Run(Base):
    __tablename__ = "runs"
    scope_id = mapped_column(sa.CHAR(64))
    id = mapped_column(sa.String(64))
    request_key = mapped_column(sa.Text, nullable=False)
    payload_hash = mapped_column(sa.CHAR(64), nullable=False)
    body = mapped_column(mysql.LONGTEXT, nullable=False)
    state = mapped_column(sa.String(32), nullable=False)
    __table_args__ = (
        sa.PrimaryKeyConstraint("scope_id", "id"),
        sa.UniqueConstraint("scope_id", name="scope_id"),
        dict(
            mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_bin"
        ),
    )


class Step(Base):
    __tablename__ = "steps"
    scope_id = mapped_column(sa.CHAR(64))
    id = mapped_column(sa.String(512))
    run_id = mapped_column(sa.String(64), nullable=False)
    body = mapped_column(mysql.LONGTEXT, nullable=False)
    state = mapped_column(sa.String(32), nullable=False)
    __table_args__ = (
        sa.PrimaryKeyConstraint("scope_id", "id"),
        sa.ForeignKeyConstraint(["scope_id", "run_id"], ["runs.scope_id", "runs.id"]),
        dict(
            mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_bin"
        ),
    )


class Plate(Base):
    __tablename__ = "plates"
    scope_id = mapped_column(sa.CHAR(64))
    id = mapped_column(sa.String(512))
    location = mapped_column(sa.String(512), nullable=False)
    certainty = mapped_column(sa.String(32), nullable=False)
    position_order = mapped_column(sa.Integer, nullable=False)
    __table_args__ = (
        sa.PrimaryKeyConstraint("scope_id", "id"),
        sa.Index("scope_id", "scope_id", "location", "position_order"),
        dict(
            mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_bin"
        ),
    )


class Command(Base):
    __tablename__ = "commands"
    scope_id = mapped_column(sa.CHAR(64))
    id = mapped_column(sa.String(64))
    step_id = mapped_column(sa.String(512), nullable=False)
    state = mapped_column(sa.String(32), nullable=False)
    started = mapped_column(mysql.DOUBLE(asdecimal=False), nullable=False)
    ended = mapped_column(mysql.DOUBLE(asdecimal=False))
    resources = mapped_column(mysql.LONGTEXT, nullable=False)
    result = mapped_column(mysql.LONGTEXT)
    attempt = mapped_column(sa.Integer, nullable=False)
    live = mapped_column(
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
    )
    __table_args__ = (
        sa.PrimaryKeyConstraint("scope_id", "id"),
        sa.UniqueConstraint("scope_id", "step_id", "attempt", name="scope_id"),
        sa.UniqueConstraint("scope_id", "step_id", "live", name="scope_id_2"),
        sa.ForeignKeyConstraint(
            ["scope_id", "step_id"], ["steps.scope_id", "steps.id"]
        ),
        dict(
            mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_bin"
        ),
    )


class Lock(Base):
    __tablename__ = "locks"
    scope_id = mapped_column(sa.CHAR(64))
    resource = mapped_column(sa.String(512))
    command_id = mapped_column(sa.String(64), nullable=False)
    __table_args__ = (
        sa.PrimaryKeyConstraint("scope_id", "resource"),
        sa.ForeignKeyConstraint(
            ["scope_id", "command_id"], ["commands.scope_id", "commands.id"]
        ),
        dict(
            mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_bin"
        ),
    )


class Alarm(Base):
    __tablename__ = "alarms"
    scope_id = mapped_column(sa.CHAR(64))
    command_id = mapped_column(sa.String(64))
    reason = mapped_column(sa.Text, nullable=False)
    state = mapped_column(sa.String(32), nullable=False)
    occurred_at = mapped_column(sa.String(40), nullable=False)
    __table_args__ = (
        sa.PrimaryKeyConstraint("scope_id", "command_id"),
        sa.Index("scope_id", "scope_id", "state", "occurred_at"),
        sa.ForeignKeyConstraint(
            ["scope_id", "command_id"], ["commands.scope_id", "commands.id"]
        ),
        dict(
            mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_bin"
        ),
    )


class RecoveryCase(Base):
    __tablename__ = "recovery_cases"
    scope_id = mapped_column(sa.CHAR(64))
    command_id = mapped_column(sa.String(64))
    state = mapped_column(sa.String(32), nullable=False)
    decision = mapped_column(sa.String(64))
    actor = mapped_column(sa.String(100))
    reason = mapped_column(sa.Text, nullable=False)
    evidence = mapped_column(mysql.LONGTEXT, nullable=False)
    __table_args__ = (
        sa.PrimaryKeyConstraint("scope_id", "command_id"),
        sa.ForeignKeyConstraint(
            ["scope_id", "command_id"], ["commands.scope_id", "commands.id"]
        ),
        dict(
            mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_bin"
        ),
    )


class Event(Base):
    __tablename__ = "events"
    scope_id = mapped_column(sa.CHAR(64))
    seq = mapped_column(sa.BigInteger)
    utc = mapped_column(sa.String(40), nullable=False)
    sim_time = mapped_column(mysql.DOUBLE(asdecimal=False), nullable=False)
    kind = mapped_column(sa.String(80), nullable=False)
    subject = mapped_column(sa.Text, nullable=False)
    body = mapped_column(mysql.LONGTEXT, nullable=False)
    __table_args__ = (
        sa.PrimaryKeyConstraint("scope_id", "seq"),
        sa.Index("scope_id", "scope_id", "utc"),
        dict(
            mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_bin"
        ),
    )


class Route(Base):
    __tablename__ = "routes"
    scope_id = mapped_column(sa.CHAR(64))
    id = mapped_column(sa.String(128))
    device_id = mapped_column(sa.String(512), nullable=False)
    payload_hash = mapped_column(sa.CHAR(64), nullable=False)
    __table_args__ = (
        sa.PrimaryKeyConstraint("scope_id", "id"),
        dict(
            mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_bin"
        ),
    )


class Action(Base):
    __tablename__ = "actions"
    scope_id = mapped_column(sa.CHAR(64))
    id = mapped_column(sa.String(128))
    payload_hash = mapped_column(sa.CHAR(64), nullable=False)
    step_id = mapped_column(sa.String(512), nullable=False)
    started = mapped_column(mysql.DOUBLE(asdecimal=False), nullable=False)
    ended = mapped_column(mysql.DOUBLE(asdecimal=False), nullable=False)
    fault = mapped_column(sa.String(32), nullable=False)
    result = mapped_column(mysql.LONGTEXT, nullable=False)
    __table_args__ = (
        sa.PrimaryKeyConstraint("scope_id", "id"),
        sa.Index("scope_id", "scope_id", "step_id"),
        dict(
            mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_bin"
        ),
    )


class DriverCommand(Base):
    __tablename__ = "driver_commands"
    scope_id = mapped_column(sa.CHAR(64))
    id = mapped_column(sa.String(128))
    payload_hash = mapped_column(sa.CHAR(64), nullable=False)
    step_id = mapped_column(sa.String(512), nullable=False)
    started = mapped_column(mysql.DOUBLE(asdecimal=False), nullable=False)
    body = mapped_column(mysql.LONGTEXT, nullable=False)
    fault = mapped_column(sa.String(32), nullable=False)
    outcome = mapped_column(sa.String(32), nullable=False)
    __table_args__ = (
        sa.PrimaryKeyConstraint("scope_id", "id"),
        sa.Index("scope_id", "scope_id", "step_id"),
        dict(
            mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_bin"
        ),
    )


class Batch(Base):
    __tablename__ = "batches"
    scope_id = mapped_column(sa.CHAR(64))
    session_id = mapped_column(sa.String(64))
    runtime_id = mapped_column(sa.CHAR(64), nullable=False)
    run_id = mapped_column(sa.String(64), nullable=False)
    created_at = mapped_column(sa.String(40), nullable=False)
    key_hash = mapped_column(sa.CHAR(64), nullable=False)
    state = mapped_column(sa.String(32), nullable=False)
    body = mapped_column(mysql.LONGTEXT, nullable=False)
    __table_args__ = (
        sa.PrimaryKeyConstraint("scope_id", "session_id"),
        sa.UniqueConstraint("runtime_id", name="runtime_id"),
        sa.UniqueConstraint("scope_id", "key_hash", name="scope_id"),
        sa.Index("scope_id_2", "scope_id", "created_at"),
        sa.Index("idx_batches_state_time", "scope_id", "state", "created_at"),
        dict(
            mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_bin"
        ),
    )


class Device(Base):
    __tablename__ = "devices"
    scope_id = mapped_column(sa.CHAR(64))
    id = mapped_column(sa.String(512))
    ordinal = mapped_column(sa.Integer, nullable=False)
    body = mapped_column(mysql.LONGTEXT, nullable=False)
    __table_args__ = (
        sa.PrimaryKeyConstraint("scope_id", "id"),
        dict(
            mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_bin"
        ),
    )


class Template(Base):
    __tablename__ = "templates"
    scope_id = mapped_column(sa.CHAR(64))
    id = mapped_column(sa.String(512))
    version = mapped_column(sa.BigInteger)
    body = mapped_column(mysql.LONGTEXT, nullable=False)
    __table_args__ = (
        sa.PrimaryKeyConstraint("scope_id", "id", "version"),
        dict(
            mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_bin"
        ),
    )


class Simulation(Base):
    __tablename__ = "simulations"
    scope_id = mapped_column(sa.CHAR(64))
    id = mapped_column(sa.String(512))
    version = mapped_column(sa.BigInteger)
    body = mapped_column(mysql.LONGTEXT, nullable=False)
    __table_args__ = (
        sa.PrimaryKeyConstraint("scope_id", "id", "version"),
        dict(
            mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_bin"
        ),
    )


class ComposerAction(Base):
    __tablename__ = "composer_actions"
    seq = mapped_column(sa.BigInteger, primary_key=True, autoincrement=True)
    scope_id = mapped_column(sa.CHAR(64), nullable=False)
    utc = mapped_column(sa.String(40), nullable=False)
    actor = mapped_column(sa.String(100), nullable=False)
    operation = mapped_column(sa.String(40), nullable=False)
    body = mapped_column(mysql.LONGTEXT, nullable=False)
    __table_args__ = (
        sa.Index("scope_id", "scope_id", "seq"),
        dict(
            mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_bin"
        ),
    )
