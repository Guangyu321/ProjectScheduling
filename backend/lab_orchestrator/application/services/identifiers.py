"""工作站内的顺序编号。"""

import re


def next_number(prefix, ids, last=0):
    """按已有序号递增，忽略可能全部为数字的旧 12 位 UUID 片段。"""
    for key in ids:
        if key.startswith(prefix) and re.fullmatch(r"[0-9]{3,11}", key[len(prefix) :]):
            last = max(last, int(key[len(prefix) :]))
    number = last + 1
    while f"{prefix}{number:03d}" in ids:
        number += 1
    return number
