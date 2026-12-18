import re
import shutil
import subprocess
from pathlib import Path
from typing import Optional

from .models import BatteryReading, health_label, plugged_label, status_label
from .paths import resource_path


class ADBError(RuntimeError):
    pass


ADDRESS_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+:\d{1,5}$")


def find_adb() -> Path:
    bundled = resource_path("vendor", "platform-tools", "adb.exe")
    if bundled.exists():
        return bundled
    system_adb = shutil.which("adb")
    if system_adb:
        return Path(system_adb)
    raise ADBError("未找到 ADB。请确认软件目录中包含 vendor/platform-tools/adb.exe。")


def validate_address(address: str) -> str:
    address = address.strip()
    if not ADDRESS_PATTERN.fullmatch(address):
        raise ADBError("地址格式应为 IP:端口，例如 192.168.1.8:5555。")
    port = int(address.rsplit(":", 1)[1])
    if not 1 <= port <= 65535:
        raise ADBError("端口号必须在 1—65535 之间。")
    return address


class ADBClient:
    def __init__(self, adb_path: Path | str | None = None):
        self.adb_path = Path(adb_path) if adb_path else find_adb()

    def run(self, args: list[str], timeout: int = 20) -> str:
        command = [str(self.adb_path), *args]
        kwargs = {
            "capture_output": True,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "timeout": timeout,
        }
        if hasattr(subprocess, "CREATE_NO_WINDOW"):
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        try:
            result = subprocess.run(command, **kwargs)
        except FileNotFoundError as exc:
            raise ADBError(f"无法启动 ADB：{self.adb_path}") from exc
        except subprocess.TimeoutExpired as exc:
            raise ADBError("ADB 操作超时，请检查手机与电脑是否仍在同一网络。") from exc
        output = "\n".join(part.strip() for part in (result.stdout, result.stderr) if part.strip())
        if result.returncode != 0:
            raise ADBError(output or f"ADB 返回错误代码 {result.returncode}。")
        return output

    def pair(self, pair_address: str, pairing_code: str) -> str:
        address = validate_address(pair_address)
        code = pairing_code.strip()
        if not code:
            raise ADBError("请输入手机显示的六位配对码。")
        output = self.run(["pair", address, code], timeout=35)
        if "successfully paired" not in output.lower():
            raise ADBError(output or "配对失败，请核对配对地址和配对码。")
        return output

    def connect(self, connection_address: str) -> str:
        address = validate_address(connection_address)
        output = self.run(["connect", address], timeout=20)
        lowered = output.lower()
        if "connected to" not in lowered and "already connected to" not in lowered:
            raise ADBError(output or "连接失败，请检查连接地址。")
        return output

    def devices(self) -> list[str]:
        output = self.run(["devices"])
        devices = []
        for line in output.splitlines()[1:]:
            parts = line.strip().split()
            if len(parts) >= 2 and parts[1] == "device":
                devices.append(parts[0])
        return devices

    def device_model(self, serial: str) -> str:
        return self.run(["-s", serial, "shell", "getprop", "ro.product.model"], timeout=10).strip()

    def read_battery(self, serial: str) -> BatteryReading:
        output = self.run(["-s", serial, "shell", "dumpsys", "battery"], timeout=12)
        return parse_battery_dump(output)


def _parse_int(values: dict[str, str], key: str) -> Optional[int]:
    try:
        return int(values[key].strip())
    except (KeyError, TypeError, ValueError):
        return None


def _parse_bool(values: dict[str, str], key: str) -> bool:
    return values.get(key, "").strip().lower() == "true"


def parse_battery_dump(output: str) -> BatteryReading:
    values: dict[str, str] = {}
    for raw_line in output.splitlines():
        line = raw_line.strip()
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        values[key.strip().lower()] = value.strip()

    temperature = _parse_int(values, "temperature")
    plugged = _parse_int(values, "plugged")
    if plugged is None:
        plugged = 0
        for key, bit in (("ac powered", 1), ("usb powered", 2), ("wireless powered", 4), ("dock powered", 8)):
            if _parse_bool(values, key):
                plugged |= bit
    return BatteryReading(
        level=_parse_int(values, "level"),
        scale=_parse_int(values, "scale"),
        voltage_mv=_parse_int(values, "voltage"),
        temperature_c=temperature / 10 if temperature is not None else None,
        status=status_label(_parse_int(values, "status")),
        plugged=plugged_label(plugged),
        health=health_label(_parse_int(values, "health")),
        technology=values.get("technology", ""),
        charge_counter_uah=_parse_int(values, "charge counter"),
    )
