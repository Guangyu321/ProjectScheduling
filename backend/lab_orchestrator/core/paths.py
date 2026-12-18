"""Repository paths anchored here so moving feature modules cannot move run data."""

from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = PACKAGE_ROOT.parent
PROJECT_ROOT = BACKEND_ROOT.parent
DEFAULT_DATA_DIR = BACKEND_ROOT / "console"
CONFIG_DIR = PACKAGE_ROOT / "config"
DEVICE_PROFILES = CONFIG_DIR / "device_profiles.json"
DEFAULT_WORKCELL = CONFIG_DIR / "workcell.json"
