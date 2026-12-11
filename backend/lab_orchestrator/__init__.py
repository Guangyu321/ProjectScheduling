"""Laboratory orchestration simulation kernel. No real-device support."""

from .execution.engine import Engine
from .devices.simulator import Simulator
from .workflows.validation import validate


def run_demo(output_dir, faults=None):
    """Run the bundled two-plate simulation and save its reports."""
    from .demos.simulation import run_demo as execute

    return execute(output_dir, faults=faults)


__all__ = ["Engine", "Simulator", "validate", "run_demo"]
