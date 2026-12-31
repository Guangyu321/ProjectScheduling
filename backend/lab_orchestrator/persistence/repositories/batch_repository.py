import json

from ..database import namespace
from ..models import Batch
from ..storage import Store, digest, encode


class BatchRepository(Store):
    def has_session(self, session_id):
        return (
            self.db.one(
                Batch, Batch.session_id == session_id, columns=(Batch.session_id,)
            )
            is not None
        )

    def batch_by_key(self, key):
        """
        按提交键查找已创建的批次。
        Args:
            key (str): 创建批次时使用的幂等键。
        Returns:
            dict 或 None: 对应的批次记录，未找到时为 None。
        """
        row = self.db.one(Batch, Batch.key_hash == digest(key), columns=(Batch.body,))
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
        self.db.add(
            Batch,
            session_id=session,
            runtime_id=runtime,
            run_id=record["run_id"],
            created_at=record["created_at"],
            key_hash=digest(record["key"]),
            state=record.get("state", "running"),
            body=encode(record),
        )

    def update_summary(self, summary):
        """
        更新历史记录中的批次状态与摘要。
        Args:
            summary (dict): 含会话标识和当前执行进度的批次摘要。
        Returns:
            None: 无返回值。
        """
        self.db.change(
            Batch,
            Batch.session_id == summary["session_id"],
            state=summary["state"],
            body=encode(summary),
        )
