"""Shared application defaults and MySQL settings, evaluated on demand."""

import json
import os
from pathlib import Path

from .paths import BACKEND_ROOT

DEFAULT_FRONTEND_ORIGINS = ("http://127.0.0.1:5173", "http://localhost:5173")


def mysql_config():
    """
    按环境变量、配置文件、默认值的优先级读取并校验 MySQL 连接参数。
    Args:
        无。
    Returns:
        dict: 主机、端口、库名、用户名和密码。
    """
    path = Path(os.getenv("LABFLOW_MYSQL_CONFIG", BACKEND_ROOT / "mysql.json"))
    settings = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
    defaults = dict(
        host="127.0.0.1", port=3306, database="labflow", user="labflow", password=""
    )
    result = {
        k: os.getenv("LABFLOW_MYSQL_" + k.upper(), settings.get(k, v))
        for k, v in defaults.items()
    }
    result["port"] = int(result["port"])
    if not 1 <= result["port"] <= 65535:
        raise ValueError("MySQL 端口应在 1 到 65535 之间")
    if any(
        not isinstance(result[k], str) or not result[k].strip()
        for k in ("host", "database", "user")
    ):
        raise ValueError("请填写 MySQL 地址、库名和用户名")
    return result
