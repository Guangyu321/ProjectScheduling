"""历史批次与事件接口。"""

from fastapi import APIRouter

from ..dependencies import FILTER_DOCS, Filters, Service

router = APIRouter(tags=["批次"])


@router.get("/history", openapi_extra=FILTER_DOCS)
def history(service: Service, params: Filters):
    """
    按筛选条件和分页参数查询批次历史。
    Args:
        service (PanelService): 当前应用绑定的工作站服务。
        params (dict[str, str]): 从查询字符串解析出的筛选条件。
    Returns:
        list: 匹配的批次摘要。
    """
    return service.call("history", **params)


@router.get("/events", openapi_extra=FILTER_DOCS)
def events(service: Service, params: Filters):
    """
    查询指定范围内的批次执行事件。
    Args:
        service (PanelService): 当前应用绑定的工作站服务。
        params (dict[str, str]): 从查询字符串解析出的筛选条件。
    Returns:
        list: 含运行标识、时间和事件详情的记录。
    """
    return service.call("events", **params)
