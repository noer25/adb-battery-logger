import os
import sys
import tempfile
from pathlib import Path

APP_NAME = "ADB电量记录仪"

_DATA_ROOT_CACHE: Path | None = None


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


def _is_writable_dir(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(prefix=".write_probe_", dir=path, delete=True):
            pass
        return True
    except OSError:
        return False


def data_root() -> Path:
    """返回可写数据根目录；exe 同级目录不可写时自动回退到当前用户 LocalAppData。"""
    global _DATA_ROOT_CACHE
    if _DATA_ROOT_CACHE is not None:
        return _DATA_ROOT_CACHE

    primary = runtime_root() / "battery_data"
    if _is_writable_dir(primary):
        _DATA_ROOT_CACHE = primary
        return primary

    local_appdata = os.environ.get("LOCALAPPDATA")
    base = Path(local_appdata) if local_appdata else Path.home() / "AppData" / "Local"
    fallback = base / APP_NAME / "battery_data"
    if _is_writable_dir(fallback):
        _DATA_ROOT_CACHE = fallback
        return fallback
    raise PermissionError(
        f"数据目录不可写：{primary}，备用目录也不可用：{fallback}。请将程序移到可写目录后重试。"
    )


def sessions_root() -> Path:
    path = data_root() / "sessions"
    path.mkdir(parents=True, exist_ok=True)
    return path


def exports_root() -> Path:
    path = data_root() / "exports"
    path.mkdir(parents=True, exist_ok=True)
    return path
