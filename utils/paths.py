import os
from pathlib import Path
import sys


PROJECT_ROOT = Path(__file__).resolve().parent.parent


def is_frozen() -> bool:
    """Return True when running inside a PyInstaller bundle."""
    return bool(getattr(sys, "frozen", False))


def resource_path(relative_path: str | Path) -> Path:
    """
    Resolve a read-only bundled resource path.
    Uses sys._MEIPASS when frozen, otherwise the project root.
    """
    rel = Path(relative_path)
    if rel.is_absolute():
        return rel
    if is_frozen() and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / rel
    return PROJECT_ROOT / rel


def app_data_path(relative_path: str | Path) -> Path:
    """
    Resolve a writable runtime state/config path.
    Uses %LOCALAPPDATA%\\Luna when frozen, otherwise the project root.
    """
    rel = Path(relative_path)
    if rel.is_absolute():
        return rel
    if is_frozen():
        local_app_data = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(local_app_data) / "Luna" / rel
    return PROJECT_ROOT / rel


def get_config_path(relative_path: str | Path = "config/model_config.json") -> Path:
    """
    Return the writable config path if it exists, otherwise the bundled default.
    """
    writable = app_data_path(relative_path)
    if writable.exists():
        return writable
    return resource_path(relative_path)
