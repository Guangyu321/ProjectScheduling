"""批次创建和控制请求。"""

from .common import Control, Object, Payload, Text


class CreateRun(Payload):
    field_error = "Unsupported submission fields"
    actor: Text | None = None
    key: Text | None = None
    scenario: Text | None = None
    parallel: bool = False
    workflow: Object | None = None
    recipe: Object | None = None


class SelectRun(Payload):
    field_error = "Batch selection requires only the operator name"
    actor: str


class Terminate(Payload):
    field_error = "Termination requires only the operator name"
    actor: Text


class Cancel(Control):
    reason: Text | None = None
