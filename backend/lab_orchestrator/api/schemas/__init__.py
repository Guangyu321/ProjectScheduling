"""保留原 api.schemas 的模型导入路径。"""

from .alarm import Acknowledge, HandleFault, Resolve
from .batch import Cancel, CreateRun, Terminate
from .common import (
    Control,
    ErrorResponse,
    Number,
    Object,
    Payload,
    RequestError,
    RequestStatus,
    Text,
)
from .device import Availability, CreateDevice, Debug, DeleteDevice, UpdateDevice
from .recipe import (
    CustomAction,
    DeleteRecipe,
    Draft,
    Preview,
    RenameRecipe,
    SaveRecipe,
    Template,
)
from .simulation import CreateSimulation, DeleteSimulation, UpdateSimulation

__all__ = [
    "Acknowledge",
    "Availability",
    "Cancel",
    "Control",
    "CreateDevice",
    "CreateRun",
    "CreateSimulation",
    "CustomAction",
    "Debug",
    "DeleteDevice",
    "DeleteRecipe",
    "DeleteSimulation",
    "Draft",
    "ErrorResponse",
    "HandleFault",
    "Number",
    "Object",
    "Payload",
    "Preview",
    "RenameRecipe",
    "RequestError",
    "RequestStatus",
    "Resolve",
    "SaveRecipe",
    "Template",
    "Terminate",
    "Text",
    "UpdateDevice",
    "UpdateSimulation",
]
