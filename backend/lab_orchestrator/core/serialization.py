"""Canonical JSON for command identity, driver evidence and persistent records."""

import hashlib
import json


def encode(value):
    """
    按键排序并生成紧凑的 JSON 文本，拒绝非有限数值。
    Args:
        value (object): 可序列化为 JSON 的数据。
    Returns:
        str: 保留 Unicode 字符的 JSON 文本。
    """
    return json.dumps(
        value,
        sort_keys=True,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    )


def digest(value):
    """
    计算规范化 JSON 数据的 SHA-256 摘要。
    Args:
        value (object): 可序列化为 JSON 的数据。
    Returns:
        str: 用于比对数据内容的十六进制摘要。
    """
    return hashlib.sha256(encode(value).encode("utf-8")).hexdigest()
