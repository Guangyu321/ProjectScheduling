"""将业务异常和 FastAPI 校验错误转换为原有 HTTP 响应。"""

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from ..application.requests import QueueBusy, RequestTimeout
from ..core.exceptions import ConflictError, ResourceNotFoundError


def error(code, message):
    """
    将错误信息包装为统一的 JSON 响应。
    Args:
        code (int): HTTP 错误状态码。
        message (object): 可转换为字符串的错误详情。
    Returns:
        JSONResponse: 带指定状态码和 error 字段的响应。
    """
    return JSONResponse({"error": str(message)}, status_code=code)


def exception_response(request: Request, exc: Exception) -> JSONResponse:
    """
    根据异常类型和请求方法选择状态码，必要时附带请求回执。
    Args:
        request (Request): 当前 HTTP 请求。
        exc (Exception): 本次处理过程中捕获的异常。
    Returns:
        JSONResponse: 供客户端识别的错误信息和状态。
    """
    if isinstance(exc, (QueueBusy, RequestTimeout)):
        return JSONResponse(
            {"error": str(exc), **exc.status},
            status_code=503 if isinstance(exc, QueueBusy) else 504,
        )
    if isinstance(exc, ResourceNotFoundError):
        return error(404, exc)
    if isinstance(exc, ConflictError):
        return error(409 if request.method == "POST" else 500, exc)
    if isinstance(exc, ValueError):
        return error(422, exc)
    if isinstance(exc, TypeError) and request.method == "POST":
        return error(422, exc)
    return error(500, exc)


def register_exception_handlers(app: FastAPI) -> None:
    """
    为应用注册请求校验及 HTTP 错误处理器。
    Args:
        app (FastAPI): 当前服务使用的应用实例。
    Returns:
        None: 无返回值。
    """

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request, exc):
        """
        提取请求校验中的首个错误并保留原始业务提示。
        Args:
            request (Request): 当前 HTTP 请求。
            exc (RequestValidationError): FastAPI 请求参数校验异常。
        Returns:
            JSONResponse: 状态码为 422 的错误响应。
        """
        first = exc.errors()[0]
        return error(422, first.get("ctx", {}).get("error", first["msg"]))

    @app.exception_handler(HTTPException)
    async def http_error(request, exc):
        """
        按原接口约定处理找不到的路径、请求方法和控制字段错误。
        Args:
            request (Request): 当前 HTTP 请求。
            exc (HTTPException): 包含状态码和错误详情的 HTTP 异常。
        Returns:
            JSONResponse: 与客户端约定一致的 HTTP 错误响应。
        """
        if exc.status_code in (404, 405):
            if request.method == "POST":
                try:
                    payload = await request.json()
                except ValueError as invalid:
                    return error(422, invalid)
                if not isinstance(payload, dict):
                    return error(422, "Body must be a JSON object")
                if request.url.path.startswith("/api/v1/simulations/"):
                    return error(422, "模拟流程操作无效")
                if type(payload.get("expected_version")) is not int:
                    return error(422, "expected_version is required")
            return error(404, "Not found")
        return error(exc.status_code, exc.detail)
