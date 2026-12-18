"""本机访问限制、跨域预检、请求跟踪与响应头。"""

import secrets
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import FastAPI, Request, Response

from ..core.config import DEFAULT_FRONTEND_ORIGINS
from ..core.logging import http_request_id, log_request_failure
from .exceptions import error, exception_response


def validate_origin(origin):
    """
    校验前端来源是否为不带路径及凭据的 HTTP 或 HTTPS 地址。
    Args:
        origin (str): 前端的协议、主机及可选端口。
    Returns:
        str: 通过校验的原始来源地址。
    """
    parsed = urlsplit(origin)
    if (
        parsed.scheme not in ("http", "https")
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.path
        or parsed.query
        or parsed.fragment
        or any(c.isspace() for c in origin)
    ):
        raise ValueError("Frontend origin must be an HTTP(S) origin without a path")
    parsed.port  # 绑定套接字前校验端口格式。
    return origin


def preflight(request):
    """
    检查跨域预检的接口路径、请求方法和请求头。
    Args:
        request (Request): 当前 HTTP 请求。
    Returns:
        Response: 校验通过时返回 204，否则返回 403 或 404。
    """
    if not request.url.path.startswith("/api/v1/"):
        return error(404, "Not found")
    method = request.headers.get("access-control-request-method")
    headers = {
        h.strip().lower()
        for h in request.headers.get("access-control-request-headers", "").split(",")
        if h.strip()
    }
    if method not in ("GET", "POST") or headers - {"content-type", "x-control-token"}:
        return error(403, "Preflight method or headers are not allowed")
    return Response(status_code=204)


def check_request(request, trusted, token):
    """
    检查请求可信度和控制令牌，限制 POST 请求体类型及大小。
    Args:
        request (Request): 当前 HTTP 请求。
        trusted (bool): 主机与来源是否均可信。
        token (str): 本应用生成的控制令牌。
    Returns:
        Response 或 None: 预检结果或拒绝响应，允许继续处理时为 None。
    """
    if request.method == "OPTIONS":
        if not trusted:
            return error(403, "Frontend origin is not allowed")
        return preflight(request)
    if request.method != "POST":
        if not trusted:
            return error(403, "Local host or frontend origin is invalid")
        return None

    supplied = request.headers.get("x-control-token", "")
    if not trusted or not secrets.compare_digest(supplied.encode(), token.encode()):
        return error(403, "Local control token or origin is invalid")
    if (
        request.headers.get("content-type", "").split(";")[0].strip()
        != "application/json"
    ):
        return error(415, "JSON request body required")
    try:
        length = int(request.headers.get("content-length", "0"))
    except ValueError:
        return error(400, "Invalid content length")
    if not 0 < length <= 1024 * 1024 or "transfer-encoding" in request.headers:
        return error(413, "Request body must be 1 byte to 1 MiB")
    return None


def register_middleware(app: FastAPI, frontend_origins=None) -> None:
    """
    校验前端来源配置并安装本机访问控制中间件。
    Args:
        app (FastAPI): 当前服务使用的应用实例。
        frontend_origins (Iterable[str] 或 None): 允许访问的前端来源，省略时采用默认列表，默认为 None。
    Returns:
        None: 无返回值。
    """
    origins = DEFAULT_FRONTEND_ORIGINS if frontend_origins is None else frontend_origins
    allowed = frozenset(validate_origin(o) for o in origins)
    app.state.frontend_origins = allowed

    @app.middleware("http")
    async def local_api(request: Request, call_next):
        # 以真实监听端口为准，不能用客户端自行提供的 Host 推导允许列表。
        """
        检查主机及来源，分配请求标识并为响应附加必要的访问控制头。
        Args:
            request (Request): 当前 HTTP 请求。
            call_next (Callable): 继续处理当前请求的异步函数。
        Returns:
            Response: 下游接口响应或中间件生成的拒绝响应。
        """
        port = request.scope["server"][1]
        hosts = (f"127.0.0.1:{port}", f"localhost:{port}")
        origin = request.headers.get("origin")
        valid_origin = (
            origin is None
            or origin in allowed
            or origin in (f"http://{hosts[0]}", f"http://{hosts[1]}")
        )
        trusted = request.headers.get("host") in hosts and valid_origin
        request_id = uuid4().hex
        response = check_request(request, trusted, app.state.control_token)
        if response is None:
            # 旧版按非空路径段匹配写操作和设备详情，静态查询仍精确匹配。
            path = request.scope["path"]
            if request.method == "POST" or path.startswith("/api/v1/devices/"):
                clean = "/" + "/".join(part for part in path.split("/") if part)
                if request.method == "POST" or clean != "/api/v1/devices":
                    request.scope["path"] = clean
            context = http_request_id.set(request_id)
            try:
                response = await call_next(request)
            except Exception as exc:
                response = exception_response(request, exc)
                if response.status_code == 500:
                    log_request_failure(exc)
            finally:
                http_request_id.reset(context)

        headers = response.headers
        headers["X-Request-ID"] = request_id
        headers["Cache-Control"] = "no-store"
        headers["X-Content-Type-Options"] = "nosniff"
        headers["Vary"] = "Origin"
        if (
            headers.get("content-type") == "application/json"
            or response.status_code == 204
        ):
            headers["Content-Type"] = "application/json; charset=utf-8"
        if not headers.get("content-type", "").startswith("text/html"):
            headers["Content-Security-Policy"] = (
                "default-src 'none'; frame-ancestors 'none'"
            )
        if origin and valid_origin:
            headers["Access-Control-Allow-Origin"] = origin
            headers["Access-Control-Expose-Headers"] = "X-Request-ID"
            if request.method == "OPTIONS":
                headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
                headers["Access-Control-Allow-Headers"] = (
                    "Content-Type, X-Control-Token"
                )
                headers["Access-Control-Max-Age"] = "600"
        return response
