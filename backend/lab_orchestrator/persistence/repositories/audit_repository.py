from ..models import ComposerAction
from ..storage import Store, encode
from ._common import utc


class AuditRepository(Store):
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
        self.db.add(
            ComposerAction,
            utc=utc(),
            actor=actor,
            operation=operation,
            body=encode(data),
        )
