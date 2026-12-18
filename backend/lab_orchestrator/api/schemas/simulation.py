"""模拟流程请求。"""

from .common import Number, Object, Payload, Text


class CreateSimulation(Payload):
    field_error = "模拟流程请求字段无效"
    actor: Text
    expected_version: Number
    recipe: Object


class UpdateSimulation(CreateSimulation):
    recipe_id: Text


class DeleteSimulation(Payload):
    field_error = "模拟流程请求字段无效"
    actor: Text
    expected_version: Number
    recipe_id: Text
