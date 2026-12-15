"""Panel CRUD and cross-batch queries. All writes use the controller connection."""
from datetime import datetime, timezone
import json
from .database import namespace
from .storage import Store, digest, encode


def utc():
    return datetime.now(timezone.utc).isoformat()


class Repository(Store):
    def configuration(self):
        cell = self.meta("topology")
        if cell is not None:
            cell["devices"] = [json.loads(row[0]) for row in self.db.execute(
                "SELECT body FROM devices WHERE scope_id=@scope_id ORDER BY ordinal")]
        return cell

    def save_configuration(self, cell):
        self.set_meta("topology", {k: v for k, v in cell.items() if k != "devices"})
        self.db.execute("DELETE FROM devices WHERE scope_id=@scope_id")
        self.db.executemany("INSERT INTO devices VALUES(@scope_id,%s,%s,%s)",
                            [(d["id"], index, encode(d)) for index, d in enumerate(cell["devices"])])

    def recipes(self, simulation=False, q=""):
        table = "simulations" if simulation else "templates"
        sql = f"SELECT body FROM {table} WHERE scope_id=@scope_id"
        args = ()
        if q:
            sql += " AND LOCATE(LOWER(%s),LOWER(CONCAT_WS(' ',id,JSON_UNQUOTE(JSON_EXTRACT(body,'$.recipe.name')))))"
            args = (q,)
        rows = [json.loads(row[0]) for row in self.db.execute(sql + " ORDER BY id,version", args)]
        return sorted(rows, key=lambda r: (r.get("file", "~"), r.get("saved_at", "")))

    def put_recipe(self, record, simulation=False):
        table = "simulations" if simulation else "templates"
        recipe = record["recipe"]
        self.db.execute(f"INSERT INTO {table} VALUES(@scope_id,%s,%s,%s) AS new ON DUPLICATE KEY UPDATE body=new.body",
                        (recipe["id"], recipe["version"], encode(record)))

    def remove_simulation(self, recipe_id, version):
        self.db.execute("DELETE FROM simulations WHERE scope_id=@scope_id AND id=%s AND version=%s",
                        (recipe_id, version))

    def audit(self, actor, operation, data):
        self.db.execute("INSERT INTO composer_actions(scope_id,utc,actor,operation,body) VALUES(@scope_id,%s,%s,%s,%s)",
                        (utc(), actor, operation, encode(data)))

    def batch_by_key(self, key):
        row = self.db.execute("SELECT body FROM batches WHERE scope_id=@scope_id AND key_hash=%s",
                              (digest(key),)).fetchone()
        return json.loads(row[0]) if row else None

    def add_batch(self, record):
        session = record["session_id"]
        runtime = namespace(self.path.parent / "batches" / session / "runtime")
        self.db.execute("INSERT INTO batches VALUES(@scope_id,%s,%s,%s,%s,%s,%s,%s)",
                        (session, runtime, record["run_id"], record["created_at"], digest(record["key"]),
                         record.get("state", "running"), encode(record)))

    def update_summary(self, summary):
        self.db.execute("UPDATE batches SET state=%s,body=%s WHERE scope_id=@scope_id AND session_id=%s",
                        (summary["state"], encode(summary), summary["session_id"]))

    def query(self, category, current, *, q="", run_id="", state="", kind="", start="", end="",
              limit=None, offset=0):
        def timestamp(value):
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
            stamp, status, fields = "e.utc", "b.state", "b.run_id,e.kind,e.subject,e.body"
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
        for expr, value in (("b.run_id=%s", run_id), (status + "=%s", state),
                            (stamp + ">=%s", start), (stamp + "<%s", end)):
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
                row["recovery"] = dict(actor=row.pop("actor"), reason=row.pop("recovery_reason"),
                                       decision=row.pop("decision"))
        return rows
