"""流程草稿、动作和模板请求。"""

from .common import Number, Object, Payload, Text


class ReserveRecipeId(Payload):
    field_error = "流程编号请求无效"
    copy_of: str | None = None
    draft_of: str | None = None


class Draft(Payload):
    field_error = "草稿请求字段无效"
    actor: Text
    operation: Text
    data: Object


class Preview(Payload):
    field_error = "Preview requires only recipe"
    recipe: Object


class CustomAction(Payload):
    field_error = "请提交一个自定义动作"
    step: Object


class SaveRecipe(Payload):
    field_error = "Save requires recipe, actor and expected_version"
    actor: Text
    expected_version: Number
    recipe: Object
    operation: Text | None = None


class Template(Payload):
    field_error = "Missing or unsupported template management fields"
    actor: Text
    expected_version: Number
    recipe_id: Text


class RenameRecipe(Template):
    name: Text


class DeleteRecipe(Template):
    version: Number
    scope: Text
