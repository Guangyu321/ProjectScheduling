"""Helpers shared by panel repositories."""

from datetime import datetime, timezone

from sqlalchemy import func


def _matches(q, *fields):
    """
    构造在多个字段的拼接文本中忽略大小写查找关键字的条件。
    Args:
        q (str): 待搜索的关键字。
        *fields (tuple): 参与拼接和匹配的列或 SQL 表达式。
    Returns:
        ColumnElement[bool]: 可用于筛选记录的 SQL 表达式。
    """
    return func.locate(func.lower(q), func.lower(func.concat_ws(" ", *fields))) > 0


def utc():
    """
    生成当前 UTC 时间戳。
    Args:
        无。
    Returns:
        str: 带时区偏移的 ISO 8601 时间字符串。
    """
    return datetime.now(timezone.utc).isoformat()
