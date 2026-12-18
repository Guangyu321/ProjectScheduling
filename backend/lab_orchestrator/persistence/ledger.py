"""基于映射类的账本仓储。所有单账本操作统一限制 scope_id。"""

from sqlalchemy import and_, case, delete, func, insert, select, update
from sqlalchemy.dialects.mysql import insert as mysql_insert
from .connections import LedgerSession
from .models import Action, Alarm, Command, DriverCommand, RecoveryCase, Run, Step


def fields(model):
    """
    从模型映射中提取可见业务字段，排除范围标识和隐藏列。
    Args:
        model (type): 对应目标表的 SQLAlchemy 映射类。
    Returns:
        tuple: 用于构造查询的模型列属性。
    """
    return tuple(
        getattr(model, col.key)
        for col in model.__table__.columns
        if col.key != "scope_id" and not col.info.get("invisible")
    )


class Ledger(LedgerSession):
    def run_summary(self):
        """
        汇总当前账本内的批次进度，无需读取工作流正文或审计明细。
        Args:
            无。
        Returns:
            dict: 运行状态、成功步骤数和总步骤数，无批次时状态为 empty。
        """
        stmt = (
            self.statement(
                Run,
                columns=(
                    Run.state,
                    func.count(case((Step.state == "succeeded", 1))).label("completed"),
                    func.count(Step.id).label("total"),
                ),
            )
            .outerjoin(Step, and_(Step.scope_id == Run.scope_id, Step.run_id == Run.id))
            .group_by(Run.state)
        )
        rows = self._execute(stmt)
        return rows[0] if rows else {"state": "empty", "completed": 0, "total": 0}

    def statement(self, model, *filters, columns=(), order_by=()):
        """
        按当前账本范围构造带条件和排序的查询。
        Args:
            model (type): 对应目标表的 SQLAlchemy 映射类。
            *filters (tuple): 限定当前账本内目标记录的 SQL 条件。
            columns (tuple): 要读取的列或表达式，留空时读取可见业务字段，默认为 ()。
            order_by (tuple): 依次应用的排序表达式，默认为 ()。
        Returns:
            Select: 尚未执行的查询语句。
        """
        return (
            select(*(columns or fields(model)))
            .where(model.scope_id == self.scope, *filters)
            .order_by(*order_by)
        )

    def rows(self, model, *filters, columns=(), order_by=()):
        """
        读取当前账本范围内符合条件的记录。
        Args:
            model (type): 对应目标表的 SQLAlchemy 映射类。
            *filters (tuple): 限定当前账本内目标记录的 SQL 条件。
            columns (tuple): 要读取的列或表达式，留空时读取可见业务字段，默认为 ()。
            order_by (tuple): 依次应用的排序表达式，默认为 ()。
        Returns:
            list[Row]: 按指定字段和排序返回的记录列表。
        """
        return self._execute(
            self.statement(model, *filters, columns=columns, order_by=order_by)
        )

    def one(self, model, *filters, columns=()):
        """
        读取当前范围内第一条匹配记录。
        Args:
            model (type): 对应目标表的 SQLAlchemy 映射类。
            *filters (tuple): 限定当前账本内目标记录的 SQL 条件。
            columns (tuple): 要读取的列或表达式，留空时读取可见业务字段，默认为 ()。
        Returns:
            Row 或 None: 首条匹配的记录，未命中时为空。
        """
        rows = self._execute(self.statement(model, *filters, columns=columns).limit(1))
        return rows[0] if rows else None

    def count(self, model):
        """
        统计指定模型在当前数据范围内的记录数。
        Args:
            model (type): 对应目标表的 SQLAlchemy 映射类。
        Returns:
            int: 当前范围的记录总数。
        """
        return self.scalar(
            select(func.count()).select_from(model).where(model.scope_id == self.scope)
        )

    def maximum(self, model, column, *filters):
        """
        查询匹配记录中指定列的最大值。
        Args:
            model (type): 对应目标表的 SQLAlchemy 映射类。
            column (ColumnElement): 需要求最大值的列。
            *filters (tuple): 限定当前账本内目标记录的 SQL 条件。
        Returns:
            object: 最大字段值，空结果或全为空值时返回 0。
        """
        return self.scalar(
            self.statement(
                model, *filters, columns=(func.coalesce(func.max(column), 0),)
            )
        )

    def add(self, model, **values):
        """
        补充当前账本范围并插入一条记录。
        Args:
            model (type): 对应目标表的 SQLAlchemy 映射类。
            **values (dict): 按模型字段名传入的值。
        Returns:
            None: 无返回值。
        """
        self._execute(insert(model).values(scope_id=self.scope, **values))

    def add_many(self, model, records):
        """
        为每条记录补充当前范围后批量写入，空集合跳过执行。
        Args:
            model (type): 对应目标表的 SQLAlchemy 映射类。
            records (Iterable[dict]): 待写入的字段映射集合。
        Returns:
            None: 无返回值。
        """
        data = [dict(item, scope_id=self.scope) for item in records]
        if data:
            self._execute(insert(model), data)

    def change(self, model, *filters, **values):
        """
        按传入字段顺序更新匹配记录，禁止修改账本范围。
        Args:
            model (type): 对应目标表的 SQLAlchemy 映射类。
            *filters (tuple): 限定当前账本内目标记录的 SQL 条件。
            **values (dict): 按模型字段名传入的值。
        Returns:
            None: 无返回值。
        """
        if "scope_id" in values:
            raise ValueError("禁止修改账本范围")
        # MySQL 按赋值顺序求值，移动样品板时须先基于旧位置计算队列顺序。
        self._execute(
            update(model)
            .where(model.scope_id == self.scope, *filters)
            .ordered_values(*[(getattr(model, k), v) for k, v in values.items()])
            .execution_options(synchronize_session=False)
        )

    def remove(self, model, *filters):
        """
        删除当前账本范围内所有符合条件的记录。
        Args:
            model (type): 对应目标表的 SQLAlchemy 映射类。
            *filters (tuple): 限定当前账本内目标记录的 SQL 条件。
        Returns:
            None: 无返回值。
        """
        self._execute(
            delete(model)
            .where(model.scope_id == self.scope, *filters)
            .execution_options(synchronize_session=False)
        )

    def upsert(self, model, changes, **values):
        """
        插入新记录或在唯一键冲突时更新指定字段，禁止更改所属范围。
        Args:
            model (type): 对应目标表的 SQLAlchemy 映射类。
            changes (dict): 唯一键冲突时需要更新的字段。
            **values (dict): 按模型字段名传入的值。
        Returns:
            None: 无返回值。
        """
        if "scope_id" in changes:
            raise ValueError("禁止修改账本范围")
        stmt = mysql_insert(model).values(scope_id=self.scope, **values)
        self._execute(stmt.on_duplicate_key_update(**changes))

    def block_command(self, command_id, reason):
        """
        登记待恢复的阻塞命令及报警，保留已经确认的报警状态。
        Args:
            command_id (str): 用于跟踪同一命令的唯一标识。
            reason (str): 本次阻塞的原因。
        Returns:
            None: 无返回值。
        """
        self.upsert(
            RecoveryCase,
            dict(state="open", reason=reason),
            command_id=command_id,
            state="open",
            reason=reason,
            evidence="{}",
        )
        # 已确认的报警不能因再次核查而退回未确认。
        state = case((Alarm.state == "acknowledged", "acknowledged"), else_="open")
        self.upsert(
            Alarm,
            dict(reason=reason, state=state),
            command_id=command_id,
            reason=reason,
            state="open",
            occurred_at="",
        )

    def blocked_command(self, command_id):
        """
        关联步骤和恢复记录以查找仍待处理的阻塞命令。
        Args:
            command_id (str): 用于跟踪同一命令的唯一标识。
        Returns:
            Row 或 None: 包含步骤正文的命令行记录，无有效恢复项时为空。
        """
        stmt = (
            self.statement(
                Command,
                Command.id == command_id,
                Command.state == "blocked",
                RecoveryCase.state == "open",
                columns=(*fields(Command), Step.body),
            )
            .select_from(Command)
            .join(
                Step,
                and_(Step.scope_id == Command.scope_id, Step.id == Command.step_id),
            )
            .join(
                RecoveryCase,
                and_(
                    RecoveryCase.scope_id == Command.scope_id,
                    RecoveryCase.command_id == Command.id,
                ),
            )
        )
        rows = self._execute(stmt)
        return rows[0] if rows else None

    def unfinished_commands(self):
        """
        找出已登记命令意图但没有对应动作结果的记录。
        Args:
            无。
        Returns:
            list[Row]: 尚未取得执行结果的命令记录。
        """
        stmt = self.statement(
            DriverCommand,
            Action.id.is_(None),
            columns=(DriverCommand.id, DriverCommand.outcome),
        )
        return self._execute(
            stmt.outerjoin(
                Action,
                and_(
                    DriverCommand.scope_id == Action.scope_id,
                    DriverCommand.id == Action.id,
                ),
            )
        )

    def command_hashes(self, command_id):
        """
        合并动作表与命令表中同一命令的请求摘要。
        Args:
            command_id (str): 用于跟踪同一命令的唯一标识。
        Returns:
            list[Row]: 含 payload_hash 的匹配记录。
        """
        a, b = (
            self.statement(m, m.id == command_id, columns=(m.payload_hash,))
            for m in (Action, DriverCommand)
        )
        return self._execute(a.union_all(b))

    def attempted(self, step_id):
        """
        检查动作表或命令表中是否已存在指定步骤的尝试记录。
        Args:
            step_id (str): 对应的工作流步骤标识。
        Returns:
            bool: 任一表存在匹配记录时为 True。
        """
        a, b = (
            self.statement(m, m.step_id == step_id, columns=(m.id,))
            for m in (Action, DriverCommand)
        )
        return self.scalar(a.union_all(b).limit(1)) is not None

    def command_count(self):
        """
        合并两张表的命令标识并去重计数。
        Args:
            无。
        Returns:
            int: 当前范围的唯一命令数量。
        """
        a, b = (self.statement(m, columns=(m.id,)) for m in (Action, DriverCommand))
        return self.scalar(select(func.count()).select_from(a.union(b).subquery()))
