"""报警确认和故障恢复请求。"""

from .common import Control, Object, Text


class Acknowledge(Control):
    field_error = "Unsupported acknowledgement fields"


class HandleFault(Control):
    field_error = "Unsupported recovery fields"
    decision: Text | None = None
    reason: Text | None = None


class Resolve(HandleFault):
    evidence: Object | None = None
