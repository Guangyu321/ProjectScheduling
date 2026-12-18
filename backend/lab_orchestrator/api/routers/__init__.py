"""集中注册 /api/v1 的业务路由及共享错误响应。"""

from fastapi import APIRouter

from ..schemas.common import ErrorResponse, RequestError
from . import (
    alarms,
    batches,
    devices,
    history,
    recipes,
    simulations,
    station,
    websocket,
)

router = APIRouter(
    prefix="/api/v1",
    responses={
        503: {"model": RequestError, "description": "队列已满，未执行"},
        504: {
            "model": RequestError,
            "description": "等待超时，按请求编号查询",
        },
        403: {"model": ErrorResponse, "description": "来源或令牌无效"},
        404: {"model": ErrorResponse, "description": "资源不存在"},
        422: {
            "model": ErrorResponse,
            "description": "请求字段或业务参数无效",
        },
    },
)

for module in (
    station,
    devices,
    history,
    alarms,
    recipes,
    simulations,
    batches,
    websocket,
):
    router.include_router(module.router)
