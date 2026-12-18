"""工作站接口。"""

from fastapi import APIRouter, HTTPException, Query, Request

from ...persistence.connections import statistics
from ..dependencies import Service
from ..schemas import common as schemas

router = APIRouter(tags=["工作站"])


@router.get("/bootstrap")
def bootstrap(request: Request, service: Service):
    """
    组装工作站启动数据并附加当前应用的控制令牌和实例标识。
    Args:
        request (Request): 当前 HTTP 请求。
        service (PanelService): 当前应用绑定的工作站服务。
    Returns:
        dict: 客户端初始化所需的配置、流程、令牌和实例信息。
    """
    return {
        **service.call("bootstrap"),
        "control_token": request.app.state.control_token,
        "server_instance": request.app.state.instance,
    }


@router.get("/requests/{request_id}", response_model=schemas.RequestStatus)
async def request_status(service: Service, request_id: str):
    """
    按请求标识查询回执，记录不存在时报告 404。
    Args:
        service (PanelService): 当前应用绑定的工作站服务。
        request_id (str): 服务为本次请求分配的标识。
    Returns:
        dict: 请求状态、超时标志及排队和执行耗时。
    """
    status = service.request_status(request_id)
    if status is None:
        raise HTTPException(status_code=404)
    return status


@router.get("/database/stats")
async def database_stats():
    """
    读取当前进程的数据库连接统计。
    Args:
        无。
    Returns:
        dict: 活动连接、角色分布、峰值和累计计数。
    """
    return statistics.snapshot()


@router.get("/state")
def state(
    service: Service,
    after_seq: int | None = Query(None, ge=0),
    run_id: str | None = None,
    since: str | None = None,
):
    """
    查询完整工作站状态，提供事件序号时按游标返回更新。
    Args:
        service (PanelService): 当前应用绑定的工作站服务。
        after_seq (int 或 None): 已接收的最后一个非负事件序号，省略时返回完整快照，默认为 None。
        run_id (str 或 None): 客户端上次读取的批次标识，用于判断是否重置事件游标，默认为 None。
        since (str 或 None): 客户端上次收到的状态发布版本，与控制版本相互独立，默认为 None。
    Returns:
        dict: 工作站快照及事件数据，游标与版本都未变化时可仅含 unchanged 标志。
    """
    if after_seq is not None:
        return service.call("state", after_seq=after_seq, run_id=run_id, since=since)
    return service.call("state")
