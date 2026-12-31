"""独立的文件日志。首次调用对应接口时读取同目录的 log.ini 并创建日志目录。"""

from configparser import ConfigParser, Error as ConfigError
from datetime import datetime
from enum import Enum
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import sys
from threading import Lock

from ..core.paths import PROJECT_ROOT

_CONFIG_FILE = Path(__file__).with_name("log.ini")
_LOG_DIR = PROJECT_ROOT / ".runtime" / "logs"
_loggers: dict[str, logging.Logger] = {}
_lock = Lock()


class LogType(Enum):
    INFO = "info"
    ERROR = "error"
    WARN = "warning"
    DEBUG = "debug"


class _MicrosecondFormatter(logging.Formatter):
    def formatTime(self, record, datefmt=None):
        return datetime.fromtimestamp(record.created).strftime("%Y-%m-%d %H:%M:%S.%f")


def _get_logger(channel: str) -> logging.Logger:
    """每个通道只初始化一次，不注册到全局日志树，也不修改已有处理器。"""
    with _lock:
        if channel in _loggers:
            return _loggers[channel]

        config = ConfigParser(interpolation=None)
        logger = logging.Logger(channel)
        logger.propagate = False
        try:
            with _CONFIG_FILE.open(encoding="utf-8-sig") as stream:
                config.read_file(stream)
            settings = config[channel]
            logger.setLevel(settings["level"].upper())
            formatter = _MicrosecondFormatter(settings["format"])
            max_bytes = int(settings["max_bytes"])
            backup_count = int(settings["backup_count"])
            if max_bytes <= 0 or backup_count <= 0:
                raise ValueError("max_bytes 和 backup_count 必须为正整数")
            path = _LOG_DIR / settings["filename"]
            path.parent.mkdir(parents=True, exist_ok=True)
            handler = RotatingFileHandler(
                path,
                maxBytes=max_bytes,
                backupCount=backup_count,
                encoding="utf-8",
                errors="backslashreplace",
            )
            handler.setFormatter(formatter)
        except (OSError, ConfigError, KeyError, ValueError) as exc:
            # 初始化失败时保留原始业务异常，改用标准错误输出。
            logger.setLevel(logging.DEBUG)
            fallback = logging.StreamHandler()
            fallback.setFormatter(
                _MicrosecondFormatter(
                    "[%(asctime)s] [%(levelname)s] [%(filename)s:%(lineno)d] %(message)s"
                )
            )
            logger.addHandler(fallback)
            logger.warning("日志通道 %s 初始化失败，改用标准错误输出：%s", channel, exc)
        else:
            logger.addHandler(handler)
        _loggers[channel] = logger
        return logger


def set_api_log(message: str) -> None:
    """记录 API 消息，定位到调用本函数的业务代码。"""
    _get_logger("api").info(message, stacklevel=2)


def output_debug_log(message: str, type: LogType = LogType.INFO) -> None:
    """记录步骤或检查点，保留原有 type 关键字和默认 INFO 级别。"""
    logger = _get_logger("debug")
    if type == LogType.DEBUG:
        logger.debug(message, stacklevel=2)
    elif type == LogType.INFO:
        logger.info(message, stacklevel=2)
    elif type == LogType.ERROR:
        logger.error(message, stacklevel=2)
    else:
        logger.warning(message, stacklevel=2)


def output_exception_log(message: str) -> None:
    """在 except 中调用时记录异常堆栈，否则只记录错误消息。"""
    _get_logger("debug").error(
        message, exc_info=sys.exception() is not None, stacklevel=2
    )
