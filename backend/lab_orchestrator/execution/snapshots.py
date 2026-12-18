"""Incremental immutable-by-convention engine read model."""

import copy
import json

from ..persistence.models import (
    Alarm,
    Command,
    Event,
    Lock,
    Plate,
    RecoveryCase,
    Run,
    Step,
)


class Snapshots:
    def snapshot(self):
        """
        深拷贝批次状态以允许调用方独立修改嵌套数据。
        Args:
            无。
        Returns:
            dict: 与内部缓存分离的完整批次快照。
        """
        return copy.deepcopy(self.current_snapshot())

    def current_snapshot(self):
        """
        在事务中读取控制线程使用的只读状态，整次读取成功后才替换缓存。
        Args:
            无。
        Returns:
            dict: 当前批次的内部快照引用。
        """
        with self.store.transaction():
            state = self._read_snapshot()
        self._latest = state
        return state

    def _read_snapshot(self):
        """
        将新增事件和命令变化合入快照，汇总板位、资源、报警与恢复记录。
        Args:
            无。
        Returns:
            dict: 带最新控制版本和执行细节的批次状态。
        """
        db = self.store.db
        run = db.one(Run, columns=(Run.id, Run.state))
        plates = db.rows(Plate, order_by=(Plate.position_order, Plate.id))
        previous = self._latest or {}
        events = previous.get("events", [])
        after = events[-1]["seq"] if events else 0
        additions = [
            {**row, "body": json.loads(row["body"])}
            for row in db.rows(Event, Event.seq > after, order_by=(Event.seq,))
        ]
        version = previous.get("version", 0)
        for event in additions:
            if event["kind"] in self.VERSION_EVENTS:
                version = event["seq"]
        commands = self._read_commands(additions)
        return {
            "run_id": run["id"] if run else None,
            "state": run["state"] if run else "empty",
            "sim_time": self.now,
            "version": version,
            "control_intent": self.store.meta("control_intent", "run"),
            "recoveries": [
                {**dict(r), "evidence": json.loads(r["evidence"])}
                for r in db.rows(RecoveryCase, order_by=(RecoveryCase.command_id,))
            ],
            "positions": {p["id"]: p["location"] for p in plates},
            "certainty": {p["id"]: p["certainty"] for p in plates},
            "steps": [
                dict(r)
                for r in db.rows(
                    Step, columns=(Step.id, Step.state), order_by=(Step.id,)
                )
            ],
            "commands": commands,
            "locks": [dict(r) for r in db.rows(Lock, order_by=(Lock.resource,))],
            "alarms": [
                dict(r)
                for r in db.rows(
                    Alarm,
                    columns=(Alarm.command_id, Alarm.reason, Alarm.state),
                    order_by=(Alarm.command_id,),
                )
            ],
            "events": events + additions if additions else events,
        }

    def _read_commands(self, additions):
        # 命令与 command_intent 在同一事务创建。终态记录不再变化，
        # 重试会创建新的命令 ID。重启时从账本完整恢复一次。
        """
        首次读取全部命令，后续只刷新未结束命令及新增事件引用的命令。
        Args:
            additions (list): 上次快照之后新增的事件。
        Returns:
            list: 按开始时间、步骤标识及尝试次数排序的命令记录。
        """
        commands = {}
        filters = ()
        if self._latest is not None:
            commands = {row["id"]: row for row in self._latest["commands"]}
            ids = {
                row["id"]
                for row in commands.values()
                if row["state"] not in ("succeeded", "not_started", "cancelled")
            }
            ids.update(
                event["body"]["command_id"]
                for event in additions
                if event["kind"] == "command_intent"
            )
            if not ids:
                return self._latest["commands"]
            filters = (Command.id.in_(ids),)
        for row in self.store.db.rows(Command, *filters):
            commands[row["id"]] = {
                **row,
                "resources": json.loads(row["resources"]),
                "result": json.loads(row["result"]) if row["result"] else None,
            }
        return sorted(
            commands.values(), key=lambda c: (c["started"], c["step_id"], c["attempt"])
        )
