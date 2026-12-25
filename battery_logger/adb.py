import re
import shutil
import socket
import subprocess
import time
from pathlib import Path
from typing import Optional

from .models import BatteryReading, health_label, plugged_label, status_label
from .paths import resource_path


class ADBError(RuntimeError):
    pass


_CHINESE_WINERROR = {
    "10061": "10061（目标计算机积极拒绝）",
    "10060": "10060（连接超时）",
    "10065": "10065（无法访问目标主机）",
}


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
    def __init__(self, adb_path: Path | str | None = None, cancel_event=None):
        self.adb_path = Path(adb_path) if adb_path else find_adb()
        self.cancel_event = cancel_event
        self._charging_stats_supported: bool | None = None

    def _cancelled(self) -> bool:
        return self.cancel_event is not None and self.cancel_event.is_set()

    def run(self, args: list[str], timeout: int = 20) -> str:
        if self._cancelled():
            raise ADBError("ADB 操作已取消。")
        command = [str(self.adb_path), *args]
        kwargs = {
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
        }
        if hasattr(subprocess, "CREATE_NO_WINDOW"):
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        try:
            proc = subprocess.Popen(command, **kwargs)
        except FileNotFoundError as exc:
            raise ADBError(f"无法启动 ADB：{self.adb_path}") from exc

        deadline = time.monotonic() + timeout
        try:
            while True:
                if self._cancelled():
                    raise ADBError("ADB 操作已取消。")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(command, timeout)
                try:
                    stdout, stderr = proc.communicate(timeout=min(0.2, remaining))
                    break
                except subprocess.TimeoutExpired:
                    continue
        except BaseException as exc:
            if proc.poll() is None:
                try:
                    proc.kill()
                except OSError:
                    pass
            try:
                proc.communicate(timeout=5)
            except Exception:
                pass
            if isinstance(exc, subprocess.TimeoutExpired):
                raise ADBError("ADB 操作超时，请检查手机与电脑是否仍在同一网络。") from exc
            raise
        output = "\n".join(part.strip() for part in (stdout, stderr) if part.strip())
        if proc.returncode != 0:
            raise ADBError(output or f"ADB 返回错误代码 {proc.returncode}。")
        return output

    def pair(self, pair_address: str, pairing_code: str) -> str:
        address = validate_address(pair_address)
        code = pairing_code.strip()
        if not code:
            raise ADBError("请输入手机显示的六位配对码。")
        output = self.run(["pair", address, code], timeout=35)
        if not _pair_succeeded(output):
            raise ADBError(_pair_failure_message(address, output))
        return output

    def connect(self, connection_address: str) -> str:
        address = validate_address(connection_address)
        output = self.run(["connect", address], timeout=20)
        if not _connect_succeeded(output):
            error = ADBError(_connect_failure_message(address, output))
            error.raw_output = output
            raise error
        return output

    def is_online(self, serial: str) -> bool:
        try:
            output = self.run(["devices"], timeout=8)
        except ADBError:
            return False
        for line in output.splitlines()[1:]:
            parts = line.strip().split()
            if len(parts) >= 2 and parts[0] == serial and parts[1] == "device":
                return True
        return False

    def refresh_wireless_address(self, serial: str) -> tuple[str, str]:
        """读取当前设备正在监听的无线调试端口并重新连接；已在线时不切换。

        无线调试关闭后重新打开会更换端口，旧地址会报 `cannot connect ... refused`。
        若手机仍通过 USB 连接，可从在线设备中读取 `service.adb.tls.port` 获取新端口。
        """
        address = validate_address(serial)
        if self.is_online(address):
            raise ADBError(
                f"{address} 当前在线，无需刷新端口。\n如果连接异常，可先点“连接”；仍失败时请关闭再打开手机“无线调试”后手动填写新端口。"
            )
        try:
            online = self.devices()
        except ADBError:
            online = []
        candidates = [s for s in online if s != address]
        if not candidates:
            raise ADBError(
                "无法读取手机当前的无线调试端口：未找到 USB 或其他在线设备。\n"
                "请用 USB 线连接手机并允许 USB 调试后重试；或查看手机“无线调试”页面显示的 IP 地址和端口并手动填写。"
            )
        read_any = False
        port_seen = ""
        for candidate in candidates:
            try:
                output = self.run(
                    ["-s", candidate, "shell", "getprop", "service.adb.tls.port"], timeout=8
                )
            except ADBError:
                continue
            read_any = True
            port = ""
            for line in reversed(output.strip().splitlines()):
                text = line.strip()
                if text.isdigit():
                    port = text
                    break
            if not port or not 1 <= int(port) <= 65535:
                continue
            port_seen = port
            new_address = f"{address.rsplit(':', 1)[0]}:{port}"
            try:
                result = self.connect(new_address)
            except ADBError:
                continue
            return new_address, result
        if port_seen:
            raise ADBError(
                f"已读取到手机无线调试端口 {port_seen}，但仍无法连接。\n"
                "请确认手机与电脑连接同一个 Wi-Fi（手机 IP 可能已变化），或重新打开“无线调试”后重试。"
            )
        if read_any:
            raise ADBError(
                "手机当前未开启“无线调试”（未能读取到监听端口）。\n"
                "请打开手机“开发者选项”→“无线调试”，查看页面显示的 IP 地址和端口并手动填写。"
            )
        raise ADBError(
            "无法读取手机当前的无线调试端口。\n"
            "请用 USB 线连接手机并允许 USB 调试后重试，或查看手机“无线调试”页面显示的 IP 地址和端口并手动填写。"
        )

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

    def read_charging_stats(self, serial: str) -> dict:
        """读取系统充电统计（部分 Android 14+ 支持）；确认设备不支持后本会话内跳过重复调用。"""
        if self._charging_stats_supported is False:
            return {}
        try:
            output = self.run(["-s", serial, "shell", "cmd", "battery", "get-charging-stats"], timeout=8)
        except ADBError as exc:
            message = str(exc).lower()
            if "unknown command" in message or "can't find service" in message:
                self._charging_stats_supported = False
            return {}
        lowered = output.lower()
        if "can't find service" in lowered or "unknown command" in lowered:
            self._charging_stats_supported = False
            return {}
        return parse_charging_stats(output)

    def read_battery(self, serial: str) -> BatteryReading:
        output = self.run(["-s", serial, "shell", "dumpsys", "battery"], timeout=12)
        return parse_battery_dump(output)


def _raw_error_code(output: str) -> str:
    codes = re.findall(r"\(\s*(\d{4,5})\s*\)", output)
    for code in codes:
        if code in _CHINESE_WINERROR:
            return _CHINESE_WINERROR[code]
    return _CHINESE_WINERROR.get(codes[-1], codes[-1]) if codes else ""


def _pair_succeeded(output: str) -> bool:
    lowered = output.lower()
    if "successfully paired" in lowered:
        return True
    if "paired to" in lowered and "failed" not in lowered and "unable" not in lowered:
        return True
    return False


def _pair_failure_message(address: str, output: str) -> str:
    lowered = output.lower()
    code = _raw_error_code(output)
    if "protocol fault" in lowered:
        reason = "配对请求被已失效的旧连接或旧配对状态干扰"
    elif (
        "wrong" in lowered
        or "incorrect" in lowered
        or "password" in lowered
        or "code" in lowered
        or "配对码" in output
    ):
        reason = "配对码不正确或已过期"
    elif "10060" in lowered or "timeout" in lowered:
        reason = "连接超时"
    elif "10061" in lowered or "refused" in lowered or "积极拒绝" in output:
        reason = "配对地址拒绝连接，配对端口可能已关闭或已变化"
    else:
        reason = "配对地址不可达或配对码已过期"
    detail = f"，系统错误 {code}" if code else ""
    return (
        f"配对失败：{reason}（{address}{detail}）。\n"
        "请保持“使用配对码配对设备”弹窗打开，重新获取新的配对地址和六位配对码后立即重试。"
    )


def _connect_succeeded(output: str) -> bool:
    lowered = output.lower()
    if any(marker in lowered for marker in ("failed", "unable to connect", "cannot connect", "refused", "no route", "offline", "protocol fault")):
        return False
    for line in lowered.splitlines():
        line = line.strip()
        if line.startswith("connected to "):
            return True
        if line.startswith("already connected to "):
            return True
    return False


def _connect_failure_message(address: str, output: str) -> str:
    lowered = output.lower()
    code = _raw_error_code(output)
    if "10061" in lowered or "refused" in lowered or "积极拒绝" in output:
        return (
            f"连接失败：{address} 拒绝了连接（系统错误 {code or '10061'}）。\n"
            "常见原因：手机的“无线调试”已关闭、无线调试端口每次打开都会变化，或手机与电脑不在同一网络。\n"
            "请打开手机“无线调试”，核对页面显示的“IP 地址和端口”与这里填写的地址是否一致；"
            "若手机曾用 USB 连接，可在“配对引导”中点击“刷新端口”尝试自动读取新端口。"
        )
    if "10060" in lowered or "timed out" in lowered:
        return (
            f"连接失败：连接 {address} 超时（系统错误 {code or '10060'}）。\n"
            "请确认手机与电脑连接同一个 Wi-Fi，且电脑防火墙未拦截 ADB；手机锁屏或休眠时也可能无法响应。"
        )
    if "10065" in lowered or "unreachable" in lowered or "no route" in lowered:
        return (
            f"连接失败：无法访问目标主机 {address}。\n"
            "请确认手机仍连接当前 Wi-Fi，IP 地址未变化，并检查路由器是否开启了 AP 隔离。"
        )
    if "offline" in lowered:
        return f"连接失败：{address} 当前处于离线状态。\n请关闭并重新打开手机“无线调试”，或重新配对后再连接。"
    if "unauthorized" in lowered:
        return f"连接失败：{address} 尚未授权。\n请解锁手机并在弹出的“允许 USB 调试”提示中点击允许，然后重试。"
    detail = output.strip().splitlines()[-1] if output.strip() else ""
    suffix = f"\n原始返回：{detail}" if detail and len(detail) <= 120 else ""
    return f"连接失败：{address} 无法建立 ADB 连接。\n请确认手机“无线调试”已开启、核对连接地址和端口是否正确，并确保手机与电脑在同一局域网。{suffix}"


def parse_charging_stats(output: str) -> dict:
    """解析 Android 14+ `cmd battery get-charging-stats` 的输出；无法识别的字段直接忽略。"""
    stats: dict = {}
    patterns = {
        "start_time_ms": r"start\s*time\s*[:=]\s*(\d+)",
        "latest_end_time_ms": r"(?:latest\s*)?end\s*time\s*[:=]\s*(\d+)",
        "charge_full_uah": r"charge\s*full(?:y|ness)?\s*[:=]\s*(\d+)",
        "cycle_count": r"cycle\s*count\s*[:=]\s*(\d+)",
        "battery_current_ua": r"battery\s*current\s*[:=]\s*(-?\d+)",
    }
    for key, pattern in patterns.items():
        match = re.search(pattern, output, re.IGNORECASE)
        if match:
            stats[key] = int(match.group(1))
    return stats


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
    status_code = _parse_int(values, "status")
    plugged = _parse_int(values, "plugged")
    if plugged is None:
        power_keys = ("ac powered", "usb powered", "wireless powered", "dock powered")
        if any(key in values for key in power_keys):
            plugged = 0
            for key, bit in (("ac powered", 1), ("usb powered", 2), ("wireless powered", 4), ("dock powered", 8)):
                if _parse_bool(values, key):
                    plugged |= bit
    return BatteryReading(
        level=_parse_int(values, "level"),
        scale=_parse_int(values, "scale"),
        voltage_mv=_parse_int(values, "voltage"),
        temperature_c=temperature / 10 if temperature is not None else None,
        status=status_label(status_code),
        plugged=plugged_label(plugged),
        health=health_label(_parse_int(values, "health")),
        technology=values.get("technology", ""),
        charge_counter_uah=_parse_int(values, "charge counter"),
        plugged_mask=plugged,
        status_code=status_code,
    )
