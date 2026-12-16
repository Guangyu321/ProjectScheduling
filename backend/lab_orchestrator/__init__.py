"""Laboratory orchestration simulation kernel. No real-device support."""

from .execution.engine import Engine
from .devices.simulator import Simulator
from .workflows.validation import validate


def run_demo(output_dir, faults=None):
    """
    运行双板模拟示例，将 JSON 报告和 HTML 时间线写入新目录。
    Args:
        output_dir (str 或 Path): 报告输出目录，必须是尚不存在的新路径。
        faults (dict 或 None): 步骤标识到 lost_ack 或 unknown 的映射，省略时不注入故障，默认为 None。
    Returns:
        dict: 模拟结束或阻塞时的批次快照。
    """
    from .demos.simulation import run_demo as execute

    return execute(output_dir, faults=faults)


__all__ = ["Engine", "Simulator", "validate", "run_demo"]
