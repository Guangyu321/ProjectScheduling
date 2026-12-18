"""按应用获取工作站服务，复用查询参数和写请求协议。"""

from typing import Annotated
from urllib.parse import parse_qsl

from fastapi import APIRouter, Depends, Request
from fastapi.routing import APIRoute
from fastapi.security import APIKeyHeader

from ..application.service import PanelService
from .schemas.common import ErrorResponse


async def get_service(request: Request) -> PanelService:
    """
    从当前请求所属的应用获取工作站服务。
    Args:
        request (Request): 当前 HTTP 请求。
    Returns:
        PanelService: 此应用绑定的服务实例。
    """
    return request.app.state.service


Service = Annotated[PanelService, Depends(get_service)]


class JsonRoute(APIRoute):
    """沿用原 JSON 解析错误和顶层对象限制，缓存的 JSON 交由 FastAPI 绑定。"""

    def get_route_handler(self):
        """
        为原路由处理器增加 POST 请求体顶层类型检查。
        Args:
            无。
        Returns:
            Callable: 校验 JSON 对象后执行原路由的异步函数。
        """
        handle = super().get_route_handler()

        async def checked(request: Request):
            """
            拒绝顶层不是对象的 POST 请求并转交其他请求。
            Args:
                request (Request): 当前 HTTP 请求。
            Returns:
                Response: 原路由处理器的响应。
            """
            if request.method == "POST" and not isinstance(await request.json(), dict):
                raise ValueError("Body must be a JSON object")
            return await handle(request)

        return checked


FILTER_FIELDS = ("q", "state", "kind", "run_id", "start", "end", "limit", "offset")
FILTER_DOCS = {
    "parameters": [
        {"name": name, "in": "query", "required": False, "schema": {"type": "string"}}
        for name in FILTER_FIELDS
    ]
}


def filters(request: Request):
    # 保持原有空值忽略、重复键取最后一个、最多 12 项的行为。
    """
    解析最多 12 个查询字段，忽略空值，重复字段取最后一个值。
    Args:
        request (Request): 当前 HTTP 请求。
    Returns:
        dict[str, str]: 通过字段白名单检查的筛选条件。
    """
    params = dict(parse_qsl(request.url.query, max_num_fields=12))
    if params.keys() - FILTER_FIELDS:
        raise ValueError("查询参数无效")
    return params


Filters = Annotated[dict[str, str], Depends(filters)]


def write_router() -> APIRouter:
    """
    创建写接口路由并声明 OpenAPI 认证方式，令牌由中间件在读取请求体前校验。
    Args:
        无。
    Returns:
        APIRouter: 使用 JSON 对象校验及统一冲突响应的路由器。
    """
    return APIRouter(
        route_class=JsonRoute,
        responses={409: {"model": ErrorResponse, "description": "操作冲突"}},
        dependencies=[Depends(APIKeyHeader(name="X-Control-Token", auto_error=False))],
    )
