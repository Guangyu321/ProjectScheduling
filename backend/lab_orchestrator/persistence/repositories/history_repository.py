from datetime import datetime, timezone
import json

from sqlalchemy import and_, func, select

from ..models import Alarm, Batch, Command, Event, RecoveryCase, Step
from ..storage import Store
from ._common import _matches


class HistoryRepository(Store):
    def query(
        self,
        category,
        current,
        *,
        q="",
        run_id="",
        state="",
        kind="",
        start="",
        end="",
        limit=None,
        offset=0,
    ):
        """
        按条件查询批次历史、执行事件、当前报警或历史报警。
        Args:
            category (str): 查询类别，可选 history、events、live_alarms 或 alarm_history。
            current (str、list 或 None): 当前批次或并行组的会话标识，用于区分实时报警和历史报警。
            q (str): 查询关键字，空字符串表示不按关键字筛选，默认为 ''。
            run_id (str): 按批次运行标识筛选，默认为 ''。
            state (str): 按状态筛选，默认为 ''。
            kind (str): 按事件类型筛选，默认为 ''。
            start (str): 起始时间，包含该时刻，默认为 ''。
            end (str): 结束时间，不包含该时刻，默认为 ''。
            limit (int、str 或 None): 每页 1 至 500 条，未指定时实时报警不限条数，其他类别取 50 条，默认为 None。
            offset (int 或 str): 分页时跳过的记录数，默认为 0。
        Returns:
            list: 符合筛选条件并按查询规则排序的记录。
        """

        def timestamp(value):
            """
            将查询时间转换为 UTC，未指定时区时按 UTC 解释。
            Args:
                value (str): 查询起止时间的 ISO 8601 字符串。
            Returns:
                str: 精确到微秒的 ISO 8601 时间，输入为空时返回空字符串。
            """
            if not value:
                return ""
            parsed = datetime.fromisoformat(value)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(timezone.utc).isoformat(timespec="microseconds")

        start, end = timestamp(start), timestamp(end)
        if start and end and start >= end:
            raise ValueError("结束时间须晚于开始时间")
        where = [Batch.scope_id == self.db.scope]
        if category == "history":
            stmt = select(Batch.body)
            stamp, status, fields = Batch.created_at, Batch.state, (Batch.body,)
        elif category == "events":
            stmt = (
                select(
                    Batch.run_id,
                    Event.seq,
                    Event.utc,
                    Event.sim_time,
                    Event.kind,
                    Event.subject,
                    Event.body,
                )
                .select_from(Batch)
                .join(Event, Event.scope_id == Batch.runtime_id)
            )
            stamp, status = Event.utc, Batch.state
            fields = (Batch.run_id, Event.kind, Event.subject, Event.body)
            if kind:
                where.append(Event.kind == kind)
        else:
            device = func.json_extract(Step.body, "$.device_id")
            stmt = (
                select(
                    Batch.run_id,
                    Alarm.command_id,
                    Alarm.reason,
                    Alarm.state,
                    Alarm.occurred_at,
                    Command.step_id,
                    func.json_unquote(device).label("device_id"),
                    RecoveryCase.actor,
                    RecoveryCase.reason.label("recovery_reason"),
                    RecoveryCase.decision,
                )
                .select_from(Batch)
                .join(Alarm, Alarm.scope_id == Batch.runtime_id)
                .join(
                    Command,
                    and_(
                        Command.scope_id == Alarm.scope_id,
                        Command.id == Alarm.command_id,
                    ),
                )
                .join(
                    Step,
                    and_(Step.scope_id == Command.scope_id, Step.id == Command.step_id),
                )
                .outerjoin(
                    RecoveryCase,
                    and_(
                        RecoveryCase.scope_id == Alarm.scope_id,
                        RecoveryCase.command_id == Alarm.command_id,
                    ),
                )
            )
            stamp, status = Alarm.occurred_at, Alarm.state
            fields = (
                Batch.run_id,
                Alarm.command_id,
                Alarm.reason,
                Command.step_id,
                device,
                RecoveryCase.actor,
                RecoveryCase.reason,
            )
            sessions = current if isinstance(current, list) else [current or ""]
            live = and_(Batch.session_id.in_(sessions), Alarm.state != "resolved")
            where.append(live if category == "live_alarms" else ~live)
        if run_id:
            where.append(Batch.run_id == run_id)
        if state:
            where.append(status == state)
        if start:
            where.append(stamp >= start)
        if end:
            where.append(stamp < end)
        if q:
            where.append(_matches(q, *fields))
        stmt = stmt.where(*where).order_by(stamp.desc())
        if category == "events":
            stmt = stmt.order_by(Event.seq.desc())
        elif category == "alarm_history":
            stmt = stmt.order_by(Alarm.command_id)
        stmt = stmt.order_by(Batch.session_id)
        if limit is None and category != "live_alarms":
            limit = 50
        if limit is not None:
            if not 1 <= int(limit) <= 500 or not 0 <= int(offset) <= 10000000:
                raise ValueError("分页范围无效")
            stmt = stmt.limit(int(limit)).offset(int(offset))
        rows = self.db._execute(stmt)
        if category == "history":
            return [json.loads(row["body"]) for row in rows]
        for row in rows:
            if category == "events":
                row["body"] = json.loads(row["body"])
            else:
                row["recovery"] = dict(
                    actor=row.pop("actor"),
                    reason=row.pop("recovery_reason"),
                    decision=row.pop("decision"),
                )
        return rows
