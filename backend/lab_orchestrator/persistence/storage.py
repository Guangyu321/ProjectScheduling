"""Durable controller state and simulation event log."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from .database import Database


def encode(value):
    return json.dumps(
        value,
        sort_keys=True,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    )


def digest(value):
    return hashlib.sha256(encode(value).encode("utf-8")).hexdigest()


class DatabaseInUseError(RuntimeError):
    """The controller lock is held by another process or Store instance."""

    def __init__(self, path):
        self.path = Path(path)
        super().__init__(
            f"Another controller owns this simulation database: {self.path}"
        )


class Store:
    def __init__(self, path):
        self.path = Path(path).resolve()
        self.db = Database(path, ("meta", "runs", "steps", "plates", "commands", "locks",
                                  "alarms", "recovery_cases", "events"))
        try:
            if not self.db.execute("SELECT GET_LOCK(SHA2(CONCAT(DATABASE(),@scope_id),256),0)").fetchone()[0]:
                raise DatabaseInUseError(self.path)
        except BaseException:
            self.close()
            raise

    def transaction(self):
        return self.db

    def move_plate(self, plate_id, location):
        position = self.db.execute(
            "SELECT COALESCE(MAX(position_order),0)+1 FROM plates WHERE scope_id=@scope_id"
        ).fetchone()[0]
        self.db.execute(
            """UPDATE plates SET position_order=IF(location=%s,position_order,%s),
               location=%s,certainty='known' WHERE scope_id=@scope_id AND id=%s""",
            (location, position, location, plate_id),
        )

    def event(self, now, kind, subject, body=None):
        seq = self.db.execute(
            "SELECT COALESCE(MAX(seq),0)+1 FROM events WHERE scope_id=@scope_id"
        ).fetchone()[0]
        utc = datetime.now(timezone.utc).isoformat()
        self.db.execute(
            "INSERT INTO events VALUES(@scope_id,%s,%s,%s,%s,%s,%s)",
            (seq, utc, now, kind, subject, encode(body or {})),
        )
        if kind == "blocked":
            self.db.execute(
                "UPDATE alarms SET occurred_at=%s WHERE scope_id=@scope_id AND command_id=%s",
                (utc, body["command_id"]),
            )

    def meta(self, key, default=None):
        row = self.db.execute("SELECT value FROM meta WHERE scope_id=@scope_id AND name=%s", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def set_meta(self, key, value):
        self.db.execute(
            "INSERT INTO meta VALUES(@scope_id,%s,%s) AS new ON DUPLICATE KEY UPDATE value=new.value",
            (key, encode(value)),
        )

    def close(self):
        if self.db is not None:
            self.db.close()
            self.db = None
