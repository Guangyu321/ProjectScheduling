"""流程接口。"""

from fastapi import APIRouter

from ..dependencies import FILTER_DOCS, Filters, Service, write_router
from ..schemas import recipe as schemas

router = APIRouter(tags=["流程"])
write = write_router()


@router.get("/recipes")
def recipes(service: Service):
    """
    列出模拟流程和已保存模板。
    Args:
        service (PanelService): 当前应用绑定的工作站服务。
    Returns:
        list: 可供流程编辑器选择的流程版本。
    """
    return service.call("recipes")


@router.get("/recipes/catalog")
def recipe_catalog(service: Service):
    """
    查询流程目录并保留导入错误。
    Args:
        service (PanelService): 当前应用绑定的工作站服务。
    Returns:
        dict: 流程记录及导入错误列表。
    """
    return service.call("recipe_catalog")


@router.get("/recipes/draft", openapi_extra=FILTER_DOCS)
def draft(service: Service, params: Filters):
    """
    读取工作站当前的流程编辑草稿。
    Args:
        service (PanelService): 当前应用绑定的工作站服务。
        params (dict[str, str]): 通过统一校验的查询参数，草稿按当前工作站读取。
    Returns:
        dict 或 None: 保存的编辑数据，无草稿时为 None。
    """
    return service.call("draft", **params)


@write.post("/recipes/reserve-id")
def reserve_recipe_id(service: Service, body: schemas.ReserveRecipeId):
    """为当前工作站预留新的流程编号。"""
    return service.call("reserve_recipe_id", **body.fields())


@write.post("/recipes/draft")
def save_draft(service: Service, body: schemas.Draft):
    """
    保存工作站流程草稿和编辑操作信息。
    Args:
        service (PanelService): 当前应用绑定的工作站服务。
        body (Draft): 草稿数据、编辑操作和操作人。
    Returns:
        dict: 包含 saved 标志的保存结果。
    """
    return service.call("save_draft", **body.fields())


@write.post("/recipes/preview")
def preview_recipe(service: Service, body: schemas.Preview):
    """
    在隔离的模拟环境中预演提交的流程。
    Args:
        service (PanelService): 当前应用绑定的工作站服务。
        body (Preview): 需要预演的流程模板。
    Returns:
        dict: 编译后的工作流、时间线及统计摘要。
    """
    return service.call("preview_recipe", **body.fields())


@write.post("/recipes/validate-action")
def validate_custom_action(service: Service, body: schemas.CustomAction):
    """
    校验自定义动作的设备能力、板位和参数。
    Args:
        service (PanelService): 当前应用绑定的工作站服务。
        body (CustomAction): 待处理的自定义动作定义。
    Returns:
        dict: 包含校验通过的 step 字段的结果。
    """
    return service.call("validate_custom_action", **body.fields())


@write.post("/recipes/save-action")
def save_custom_action(service: Service, body: schemas.CustomAction):
    """
    将校验后的自定义动作加入工作站动作库。
    Args:
        service (PanelService): 当前应用绑定的工作站服务。
        body (CustomAction): 待处理的自定义动作定义。
    Returns:
        dict: 包含已保存动作的 step 字段。
    """
    return service.call("save_custom_action", **body.fields())


@write.post("/recipes", status_code=201)
def save_recipe(service: Service, body: schemas.SaveRecipe):
    """
    校验并保存流程模板或模板副本。
    Args:
        service (PanelService): 当前应用绑定的工作站服务。
        body (SaveRecipe): 流程模板、操作人、预期版本和保存方式。
    Returns:
        dict: 新增的模板版本记录。
    """
    return service.call("save_recipe", **body.fields())


@write.post("/recipes/rename")
def rename_recipe(service: Service, body: schemas.RenameRecipe):
    """
    基于现有流程模板创建改名后的版本。
    Args:
        service (PanelService): 当前应用绑定的工作站服务。
        body (RenameRecipe): 模板标识、新名称、操作人及预期版本。
    Returns:
        dict: 改名后的模板版本记录。
    """
    return service.call("rename_recipe", **body.fields())


@write.post("/recipes/delete")
def delete_recipe(service: Service, body: schemas.DeleteRecipe):
    """
    按指定范围删除模板版本。
    Args:
        service (PanelService): 当前应用绑定的工作站服务。
        body (DeleteRecipe): 模板标识、删除版本和范围、操作人及预期版本。
    Returns:
        dict: 模板标识及被删除的版本号列表。
    """
    return service.call("delete_recipe", **body.fields())


router.include_router(write)
