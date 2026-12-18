"""设备配置和调试请求。"""

from typing import Any

from pydantic import SkipValidation

from .common import Object, Payload, Text


class Debug(Payload):
    field_error = "设备调试请求字段无效"
    capability: Text
    parameter_value: Any
    input_data: Object
    expected_revision: Text


class Availability(Payload):
    field_error = "Availability requires enabled and actor"
    enabled: SkipValidation[bool]
    actor: Text


class DeleteDevice(Payload):
    field_error = "设备配置请求字段无效"
    actor: Text
    expected_revision: Text


class UpdateDevice(DeleteDevice):
    device: Object


class CreateDevice(UpdateDevice):
    field_error = "缺少新增设备所需字段"
