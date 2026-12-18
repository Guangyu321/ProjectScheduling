"""模拟流程接口。"""

from fastapi import APIRouter

from ..dependencies import FILTER_DOCS, Filters, Service, write_router
from ..schemas import simulation as schemas

router = APIRouter(tags=["模拟流程"])
write = write_router()


@router.get("/simulations", openapi_extra=FILTER_DOCS)
def simulations(service: Service, params: Filters):
    """
    按查询条件列出已保存的模拟流程。
    Args:
        service (PanelService): 当前应用绑定的工作站服务。
        params (dict[str, str]): 从查询字符串解析出的筛选条件。
    Returns:
        list: 匹配的模拟流程记录。
    """
    return service.call("simulations", **params)


@write.post("/simulations")
@write.post("/simulations/create")
def create_simulation(service: Service, body: schemas.CreateSimulation):
    """
    校验并新增模拟流程。
    Args:
        service (PanelService): 当前应用绑定的工作站服务。
        body (CreateSimulation): 新流程、操作人和初始预期版本。
    Returns:
        dict: 首个版本的模拟流程记录。
    """
    return service.call("create_simulation", **body.fields())


@write.post("/simulations/update")
def update_simulation(service: Service, body: schemas.UpdateSimulation):
    """
    核对现有版本并保存模拟流程变更。
    Args:
        service (PanelService): 当前应用绑定的工作站服务。
        body (UpdateSimulation): 流程标识、修改后的流程、操作人及预期版本。
    Returns:
        dict: 更新后的模拟流程记录。
    """
    return service.call("update_simulation", **body.fields())


@write.post("/simulations/delete")
def delete_simulation(service: Service, body: schemas.DeleteSimulation):
    """
    删除指定版本的模拟流程。
    Args:
        service (PanelService): 当前应用绑定的工作站服务。
        body (DeleteSimulation): 流程标识、操作人及预期版本。
    Returns:
        dict: 被删除的流程标识。
    """
    return service.call("delete_simulation", **body.fields())


router.include_router(write)
