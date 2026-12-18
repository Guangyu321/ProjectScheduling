"""Application logging. Leave host and Uvicorn handlers untouched."""

from contextvars import ContextVar
import logging

http_request_id = ContextVar("http_request_id", default=None)
logger = logging.getLogger("lab_orchestrator")


def configure_logging():
    """
    仅在宿主未配置日志时为命令行入口设置控制台日志。
    Args:
        无。
    Returns:
        None: 无返回值。
    """
    if not logger.hasHandlers():
        handler = logging.StreamHandler()
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
        )
        logger.addHandler(handler)


def log_request_failure(exc):
    """
    使用请求标识记录意外异常，避免记录业务请求体或 SQL 参数。
    Args:
        exc (Exception): 本次处理过程中捕获的异常。
    Returns:
        None: 无返回值。
    """
    logger.error(
        "request_id=%s exception=%s", http_request_id.get(), type(exc).__name__
    )
