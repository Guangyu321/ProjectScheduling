"""Compatibility entrypoint for ``python -m lab_orchestrator.demo``.

The implementation lives in demos.simulation; keep existing launch commands valid.
"""

from .demos.simulation import main, run_demo, write_timeline

__all__ = ["main", "run_demo", "write_timeline"]

if __name__ == "__main__":
    main()
