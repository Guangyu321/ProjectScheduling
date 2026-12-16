"""Panel CRUD and cross-batch queries. All writes use the controller connection."""

from datetime import datetime, timezone
import json
from .database import namespace
from .storage import Store, digest, encode


def utc():
    """
    生成当前 UTC 时间戳。
    Args:
        无。
    Returns:
        str: 带时区偏移的 ISO 8601 时间字符串。
    """
    return datetime.now(timezone.utc).isoformat()


class Repository(Store):
    def configuration(self):
        """
        读取工作站拓扑并组装设备配置。
        Args:
            无。
        Returns:
            dict 或 None: 已保存的工作站配置，尚未配置时为 None。
        """
        cell = self.meta("topology")
        if cell is not None:
            cell["devices"] = [
                json.loads(row[0])
                for row in self.db.execute(
                    "SELECT body FROM devices WHERE scope_id=@scope_id ORDER BY ordinal"
                )
            ]
        return cell

    def save_configuration(self, cell):
        """
        保存工作站拓扑和设备配置。
        Args:
            cell (dict): 工作站的设备、板位、资源和转运配置。
        Returns:
            None: 无返回值。
        """
        self.set_meta("topology", {k: v for k, v in cell.items() if k != "devices"})
        self.db.execute("DELETE FROM devices WHERE scope_id=@scope_id")
        self.db.executemany(
            "INSERT INTO devices VALUES(@scope_id,%s,%s,%s)",
            [(d["id"], index, encode(d)) for index, d in enumerate(cell["devices"])],
        )

    def recipes(self, simulation=False, q=""):
        """
        按标识或名称筛选模拟流程或模板版本并排序。
        Args:
            simulation (bool): True 表示模拟流程，False 表示流程模板，默认为 False。
            q (str): 查询关键字，空字符串表示不按关键字筛选，默认为 ''。
        Returns:
            list: 解码并排序后的流程记录。
        """
        table = "simulations" if simulation else "templates"
        sql = f"SELECT body FROM {table} WHERE scope_id=@scope_id"
        args = ()
        if q:
            sql += " AND LOCATE(LOWER(%s),LOWER(CONCAT_WS(' ',id,JSON_UNQUOTE(JSON_EXTRACT(body,'$.recipe.name')))))"
            args = (q,)
        rows = [
            json.loads(row[0])
            for row in self.db.execute(sql + " ORDER BY id,version", args)
        ]
        return sorted(rows, key=lambda r: (r.get("file", "~"), r.get("saved_at", "")))

    def put_recipe(self, record, simulation=False):
        """
        写入或更新指定版本的流程记录。
        Args:
            record (dict): 含流程定义及版本信息的保存记录。
            simulation (bool): True 表示模拟流程，False 表示流程模板，默认为 False。
        Returns:
            None: 无返回值。
        """
        table = "simulations" if simulation else "templates"
        recipe = record["recipe"]
        self.db.execute(
            f"INSERT INTO {table} VALUES(@scope_id,%s,%s,%s) AS new ON DUPLICATE KEY UPDATE body=new.body",
            (recipe["id"], recipe["version"], encode(record)),
        )

    def remove_simulation(self, recipe_id, version):
        """
        删除指定标识和版本的模拟流程。
        Args:
            recipe_id (str): 流程模板标识。
            version (int): 要删除的流程版本号。
        Returns:
            None: 无返回值。
        """
        self.db.execute(
            "DELETE FROM simulations WHERE scope_id=@scope_id AND id=%s AND version=%s",
            (recipe_id, version),
        )

    def audit(self, actor, operation, data):
        """
        写入操作人、操作类型和详细内容的审计记录。
        Args:
            actor (str): 执行本次操作的人员姓名。
            operation (str): 被审计的操作名称。
            data (dict): 本次操作的详细信息。
        Returns:
            None: 无返回值。
        """
        self.db.execute(
            "INSERT INTO composer_actions(scope_id,utc,actor,operation,body) VALUES(@scope_id,%s,%s,%s,%s)",
            (utc(), actor, operation, encode(data)),
        )

    def batch_by_key(self, key):
        """
        按提交键查找已创建的批次。
        Args:
            key (str): 创建批次时使用的幂等键。
        Returns:
            dict 或 None: 对应的批次记录，未找到时为 None。
        """
        row = self.db.execute(
            "SELECT body FROM batches WHERE scope_id=@scope_id AND key_hash=%s",
            (digest(key),),
        ).fetchone()
        return json.loads(row[0]) if row else None

    def add_batch(self, record):
        """
        将新批次登记到工作站的批次历史中。
        Args:
            record (dict): 含会话标识、运行标识和提交信息的批次记录。
        Returns:
            None: 无返回值。
        """
        session = record["session_id"]
        runtime = namespace(self.path.parent / "batches" / session / "runtime")
        self.db.execute(
            "INSERT INTO batches VALUES(@scope_id,%s,%s,%s,%s,%s,%s,%s)",
            (
                session,
                runtime,
                record["run_id"],
                record["created_at"],
                digest(record["key"]),
                record.get("state", "running"),
                encode(record),
            ),
        )

    def update_summary(self, summary):
        """
        更新历史记录中的批次状态与摘要。
        Args:
            summary (dict): 含会话标识和当前执行进度的批次摘要。
        Returns:
            None: 无返回值。
        """
        self.db.execute(
            "UPDATE batches SET state=%s,body=%s WHERE scope_id=@scope_id AND session_id=%s",
            (summary["state"], encode(summary), summary["session_id"]),
        )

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
            current (str 或 None): 当前批次会话标识，用于限定当前报警。
            q (str): 查询关键字，空字符串表示不按关键字筛选，默认为 ''。
            run_id (str): 按批次运行标识筛选，默认为 ''。
            state (str): 按状态筛选，默认为 ''。
            kind (str): 按事件类型筛选，默认为 ''。
            start (str): 起始时间，包含该时刻，默认为 ''。
            end (str): 结束时间，不包含该时刻，默认为 ''。
            limit (int、str 或 None): 每页记录数，范围为 1 至 500，省略时不分页，默认为 None。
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
        where = ["b.scope_id=@scope_id"]
        args = []
        if category == "history":
            sql = "SELECT b.body FROM batches b"
            stamp, status, fields = "b.created_at", "b.state", "b.body"
        elif category == "events":
            sql = """SELECT b.run_id,e.seq,e.utc,e.sim_time,e.kind,e.subject,e.body
                     FROM batches b JOIN events e ON e.scope_id=b.runtime_id"""
            stamp, status, fields = (
                "e.utc",
                "b.state",
                "b.run_id,e.kind,e.subject,e.body",
            )
            if kind:
                where.append("e.kind=%s")
                args.append(kind)
        else:
            sql = """SELECT b.run_id,a.command_id,a.reason,a.state,a.occurred_at,c.step_id,
                            JSON_UNQUOTE(JSON_EXTRACT(s.body,'$.device_id')) AS device_id,
                            r.actor,r.reason AS recovery_reason,r.decision
                     FROM batches b JOIN alarms a ON a.scope_id=b.runtime_id
                     JOIN commands c ON c.scope_id=a.scope_id AND c.id=a.command_id
                     JOIN steps s ON s.scope_id=c.scope_id AND s.id=c.step_id
                     LEFT JOIN recovery_cases r ON r.scope_id=a.scope_id AND r.command_id=a.command_id"""
            stamp, status = "a.occurred_at", "a.state"
            fields = "b.run_id,a.command_id,a.reason,c.step_id,JSON_EXTRACT(s.body,'$.device_id'),r.actor,r.reason"
            live = "(b.session_id=%s AND a.state!='resolved')"
            where.append(live if category == "live_alarms" else "NOT " + live)
            args.append(current or "")
        for expr, value in (
            ("b.run_id=%s", run_id),
            (status + "=%s", state),
            (stamp + ">=%s", start),
            (stamp + "<%s", end),
        ):
            if value:
                where.append(expr)
                args.append(value)
        if q:
            where.append(f"LOCATE(LOWER(%s),LOWER(CONCAT_WS(' ',{fields})))>0")
            args.append(q)
        sql += " WHERE " + " AND ".join(where) + " ORDER BY " + stamp + " DESC"
        if category == "events":
            sql += ",e.seq DESC"
        if limit is not None:
            if not 1 <= int(limit) <= 500 or not 0 <= int(offset) <= 10000000:
                raise ValueError("分页范围无效")
            sql += " LIMIT %s OFFSET %s"
            args.extend((int(limit), int(offset)))
        rows = list(self.db.execute(sql, args))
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
