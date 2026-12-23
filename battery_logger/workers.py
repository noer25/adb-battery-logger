from typing import Callable

from PySide6.QtCore import QThread, Signal

from .adb import ADBClient


class ADBActionWorker(QThread):
    succeeded = Signal(object)
    failed = Signal(str)
    raw_failed = Signal(str)

    def __init__(self, action: Callable, parent=None):
        super().__init__(parent)
        self._action = action

    def run(self) -> None:
        try:
            self.succeeded.emit(self._action())
        except Exception as exc:
            self.raw_failed.emit(getattr(exc, "raw_output", "") or "")
            self.failed.emit(str(exc))


class BatteryWorker(QThread):
    """按间隔读取 `dumpsys battery`。

    - `include_details=True` 时，每次采样额外附带系统充电统计（仅 Android 14+ 支持，
      读取失败自动跳过），随读数一起通过 `reading_ready` 发出 `(reading, details)`；
    - 每读取 `checkpoint_every` 个周期后发出 `checkpoint_due`，供调用方把会话
      元数据落盘（耗时操作由调用方放入后台线程）。
    """

    reading_ready = Signal(object)
    error_occurred = Signal(str)
    recovered = Signal()
    checkpoint_due = Signal()

    def __init__(self, adb_path, serial: str, interval: float, parent=None, include_details: bool = False, checkpoint_every: int = 30):
        super().__init__(parent)
        self.adb_path = adb_path
        self.serial = serial
        self.interval = interval
        self.include_details = include_details
        self.checkpoint_every = max(1, checkpoint_every)
        self._stop_requested = False
        self._cycle_count = 0

    def _emit_reading(self, reading, details: dict | None = None) -> None:
        if self.include_details:
            self.reading_ready.emit((reading, details or {}))
        else:
            self.reading_ready.emit(reading)

    def _sleep(self, seconds: float) -> None:
        # 使用短等待分段，停止测试时无需等待完整采样周期。
        remaining = seconds
        while remaining > 0 and not self._stop_requested:
            chunk = min(0.2, remaining)
            self.msleep(int(chunk * 1000))
            remaining -= chunk

    def _try_reconnect(self, client: ADBClient) -> bool:
        if self._stop_requested:
            return False
        try:
            client.connect(self.serial)
            return True
        except Exception:
            return False

    def run(self) -> None:
        client = ADBClient(self.adb_path)
        errors = 0
        while not self._stop_requested:
            try:
                reading = client.read_battery(self.serial)
                details = client.read_charging_stats(self.serial) if self.include_details else {}
                self._emit_reading(reading, details)
                if errors:
                    self.recovered.emit()
                errors = 0
                self._cycle_count += 1
                if self._cycle_count % self.checkpoint_every == 0:
                    self.checkpoint_due.emit()
            except Exception as exc:
                errors += 1
                if errors == 1 or errors % 10 == 0:
                    self.error_occurred.emit(f"第 {errors} 次读取失败：{exc}")
                # 无线 ADB 断线后需要重新 connect 才能恢复，每隔若干个周期尝试一次。
                if errors % 3 == 0:
                    self._try_reconnect(client)
                self._sleep(self.interval)
                continue
            self._sleep(self.interval)

    def stop(self) -> None:
        self._stop_requested = True
