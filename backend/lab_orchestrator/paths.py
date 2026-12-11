"""Repository paths anchored here so moving feature modules cannot move run data."""

from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parent
BACKEND_ROOT = PACKAGE_ROOT.parent
PROJECT_ROOT = BACKEND_ROOT.parent
EXAMPLES_DIR = BACKEND_ROOT / "examples"
DEFAULT_DATA_DIR = PROJECT_ROOT / ".runtime" / "console"
