import sys
from pathlib import Path

APP_NAME = "ADB电量记录仪"


def project_root() -> Path:
    return Path(__file__).resolve().parent.parent


def resource_root() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return project_root()


def runtime_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return project_root()


def resource_path(*parts: str) -> Path:
    return resource_root().joinpath(*parts)


def data_root() -> Path:
    path = runtime_root() / "battery_data"
    path.mkdir(parents=True, exist_ok=True)
    return path


def sessions_root() -> Path:
    path = data_root() / "sessions"
    path.mkdir(parents=True, exist_ok=True)
    return path


def exports_root() -> Path:
    path = data_root() / "exports"
    path.mkdir(parents=True, exist_ok=True)
    return path
