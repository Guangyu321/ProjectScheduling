"""报警接口。"""

from fastapi import APIRouter

from ..dependencies import FILTER_DOCS, Filters, Service, write_router
from ..schemas import alarm as schemas

router = APIRouter(tags=["报警"])
write = write_router()


@router.get("/alarms/live", openapi_extra=FILTER_DOCS)
def live_alarms(service: Service, params: Filters):
    """
    按条件查询当前批次组的未解决报警。
    Args:
        service (PanelService): 当前应用绑定的工作站服务。
        params (dict[str, str]): 从查询字符串解析出的筛选条件。
    Returns:
        list: 符合条件的实时报警记录。
    """
    return service.call("live_alarms", **params)


@router.get("/alarms/history", openapi_extra=FILTER_DOCS)
def alarm_history(service: Service, params: Filters):
    """
    按条件查询已解决或不属于当前批次组的报警。
    Args:
        service (PanelService): 当前应用绑定的工作站服务。
        params (dict[str, str]): 从查询字符串解析出的筛选条件。
    Returns:
        list: 匹配的历史报警记录。
    """
    return service.call("alarm_history", **params)


@write.post("/alarms/{command_id}/acknowledge")
def acknowledge_alarm(service: Service, command_id: str, body: schemas.Acknowledge):
    """
    登记操作人对命令报警的确认，保留待处理故障。
    Args:
        service (PanelService): 当前应用绑定的工作站服务。
        command_id (str): 用于跟踪同一命令的唯一标识。
        body (Acknowledge): 操作人和确认报警所依据的控制版本。
    Returns:
        dict: 操作完成后的工作站状态。
    """
    return service.call("acknowledge_alarm", command_id=command_id, **body.fields())


@write.post("/recoveries/{command_id}/resolve")
def resolve(service: Service, command_id: str, body: schemas.Resolve):
    """
    提交人工观察凭据和恢复决定，核实阻塞命令。
    Args:
        service (PanelService): 当前应用绑定的工作站服务。
        command_id (str): 用于跟踪同一命令的唯一标识。
        body (Resolve): 恢复决定、操作人、原因、观察凭据及预期版本。
    Returns:
        dict: 操作完成后的工作站状态。
    """
    return service.call("resolve", command_id=command_id, **body.fields())


@write.post("/recoveries/{command_id}/handle")
def handle_fault(service: Service, command_id: str, body: schemas.HandleFault):
    """
    按操作人的选择处理模拟步骤故障。
    Args:
        service (PanelService): 当前应用绑定的工作站服务。
        command_id (str): 用于跟踪同一命令的唯一标识。
        body (HandleFault): 故障处理决定、操作人、原因和预期版本。
    Returns:
        dict: 操作完成后的工作站状态。
    """
    return service.call("handle_fault", command_id=command_id, **body.fields())


router.include_router(write)
