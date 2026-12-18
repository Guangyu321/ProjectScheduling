"""设备接口。"""

from fastapi import APIRouter

from ..dependencies import FILTER_DOCS, Filters, Service, write_router
from ..schemas import device as schemas

router = APIRouter(tags=["设备"])
write = write_router()


@router.get("/drivers")
def drivers(service: Service):
    """
    查询工作站已注册或正在使用的设备驱动。
    Args:
        service (PanelService): 当前应用绑定的工作站服务。
    Returns:
        list: 驱动标识或当前设备的驱动能力清单。
    """
    return service.call("drivers")


@router.get("/devices", openapi_extra=FILTER_DOCS)
def devices(service: Service, params: Filters):
    """
    按关键字和设备状态筛选工作站设备。
    Args:
        service (PanelService): 当前应用绑定的工作站服务。
        params (dict[str, str]): 从查询字符串解析出的筛选条件。
    Returns:
        list: 匹配的设备状态记录。
    """
    return service.call("devices", **params)


@router.get("/devices/{device_id}")
def device(service: Service, device_id: str):
    """
    查询单台设备的配置及可编辑范围。
    Args:
        service (PanelService): 当前应用绑定的工作站服务。
        device_id (str): 目标设备的唯一标识。
    Returns:
        dict: 设备、板位、资源和配置版本信息。
    """
    return service.call("device", device_id=device_id)


@router.get("/devices/{device_id}/debug")
def debug_options(service: Service, device_id: str):
    """
    获取单台设备支持的模拟调试动作。
    Args:
        service (PanelService): 当前应用绑定的工作站服务。
        device_id (str): 目标设备的唯一标识。
    Returns:
        dict: 工作站配置版本及动作参数选项。
    """
    return service.call("debug_device", device_id=device_id)


@write.post("/devices/{device_id}/debug")
def debug_device(service: Service, device_id: str, body: schemas.Debug):
    """
    提交指定设备的调试动作并获取模拟输入输出。
    Args:
        service (PanelService): 当前应用绑定的工作站服务。
        device_id (str): 目标设备的唯一标识。
        body (Debug): 调试能力、参数值、输入数据和预期配置版本。
    Returns:
        dict: 本次调试的输入、参数、输出及时间记录。
    """
    return service.call("debug_device", device_id=device_id, submission=body.fields())


@write.post("/devices", status_code=201)
def create_device(service: Service, body: schemas.CreateDevice):
    """
    在指定工作站版本上新增设备。
    Args:
        service (PanelService): 当前应用绑定的工作站服务。
        body (CreateDevice): 新设备配置、操作人和预期配置版本。
    Returns:
        dict: 操作完成后的工作站状态。
    """
    return service.call("create_device", **body.fields())


@write.post("/devices/{device_id}/configuration")
def update_device(service: Service, device_id: str, body: schemas.UpdateDevice):
    """
    更新目标设备的配置及关联板位。
    Args:
        service (PanelService): 当前应用绑定的工作站服务。
        device_id (str): 目标设备的唯一标识。
        body (UpdateDevice): 设备变更字段、操作人和预期配置版本。
    Returns:
        dict: 操作完成后的工作站状态。
    """
    return service.call("update_device", device_id=device_id, **body.fields())


@write.post("/devices/{device_id}/delete")
def delete_device(service: Service, device_id: str, body: schemas.DeleteDevice):
    """
    检查设备引用并删除指定设备。
    Args:
        service (PanelService): 当前应用绑定的工作站服务。
        device_id (str): 目标设备的唯一标识。
        body (DeleteDevice): 请求删除设备的操作人和预期配置版本。
    Returns:
        dict: 操作完成后的工作站状态。
    """
    return service.call("delete_device", device_id=device_id, **body.fields())


@write.post("/devices/{device_id}/availability")
def availability(service: Service, device_id: str, body: schemas.Availability):
    """
    更新指定设备的手动上下线设置。
    Args:
        service (PanelService): 当前应用绑定的工作站服务。
        device_id (str): 目标设备的唯一标识。
        body (Availability): 目标启用状态和操作人。
    Returns:
        dict: 操作完成后的工作站状态。
    """
    return service.call("set_device_enabled", device_id=device_id, **body.fields())


router.include_router(write)
