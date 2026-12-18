"""本机 FastAPI 应用组装与实例配置。"""

import secrets

from fastapi import FastAPI

from .exceptions import register_exception_handlers
from .middleware import register_middleware
from .routers import router


def create_app(service, frontend_origins=None):
    """
    为已有工作站服务创建 FastAPI 应用，服务由启动入口负责关闭。
    Args:
        service (PanelService): 当前应用绑定的工作站服务。
        frontend_origins (Iterable[str] 或 None): 允许访问的前端来源，省略时采用默认列表，默认为 None。
    Returns:
        FastAPI: 已配置路由、中间件和异常处理器的应用。
    """
    app = FastAPI(
        title="LabFlow 工作站 API",
        version="1",
        redirect_slashes=False,
        redoc_url=None,
        swagger_ui_parameters={"validatorUrl": None},
    )
    app.state.service = service
    app.state.control_token = secrets.token_urlsafe(32)
    app.state.instance = secrets.token_urlsafe(16)
    register_exception_handlers(app)
    register_middleware(app, frontend_origins)
    app.include_router(router)
    return app
