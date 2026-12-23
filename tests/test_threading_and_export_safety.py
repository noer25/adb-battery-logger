import json
import os
import sys
import threading
import time
from pathlib import Path

import pytest
from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QApplication

from battery_logger.adb import ADBClient, ADBError
from battery_logger.charging import ChargingSession
from battery_logger.exporter import export_charging_session, export_session
from battery_logger.models import BatteryReading
from battery_logger.pairing_dialog import PairingDialog
from battery_logger.paths import resource_path
from battery_logger.session import RecordingSession
from battery_logger.settings import SettingsStore
from battery_logger.templates import TemplateManager
from battery_logger.workers import BatteryWorker

app = QApplication.instance() or QApplication([])


def _spin(seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        QCoreApplication.processEvents()
        time.sleep(0.01)


def make_window(tmp_path, monkeypatch):
    from battery_logger.main_window import MainWindow

    monkeypatch.setattr("battery_logger.session.sessions_root", lambda: tmp_path / "sessions")
    monkeypatch.setattr("battery_logger.main_window.SettingsStore", lambda: SettingsStore(tmp_path / "settings.json"))
    monkeypatch.setattr("battery_logger.main_window.TemplateManager", lambda: TemplateManager(tmp_path / "templates"))
    window = MainWindow()
    window.adb_path = str(tmp_path / "adb.exe")
    window.serial = "127.0.0.1:5555"
    window.model_input.setText("测试手机")
    return window


def test_adb_client_cancels_running_subprocess_promptly():
    cancel = threading.Event()
    timer = threading.Timer(0.25, cancel.set)
    timer.start()
    started = time.monotonic()
    client = ADBClient(sys.executable, cancel_event=cancel)
    try:
        with pytest.raises(ADBError, match="取消"):
            client.run(["-c", "import time; time.sleep(30)"], timeout=20)
    finally:
        timer.cancel()
    assert time.monotonic() - started < 5


def test_adb_client_timeout_raises_chinese_adb_error_and_normal_output():
    client = ADBClient(sys.executable)
    started = time.monotonic()
    with pytest.raises(ADBError, match="超时"):
        client.run(["-c", "import time; time.sleep(10)"], timeout=1)
    assert time.monotonic() - started < 6
    assert client.run(["-c", "print('hello-adb')"], timeout=10) == "hello-adb"


def test_battery_worker_stop_interrupts_active_read_and_pause_blocks_reads():
    cancel_seen = []

    class SlowClient:
        def __init__(self, adb_path, cancel_event=None):
            self.cancel_event = cancel_event

        def read_battery(self, serial):
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                if self.cancel_event is not None and self.cancel_event.is_set():
                    cancel_seen.append(True)
                    raise ADBError("cancelled")
                time.sleep(0.01)
            raise ADBError("slow timeout")

        def read_charging_stats(self, serial):
            return {}

        def connect(self, serial):
            return "ok"

    import battery_logger.workers as workers_mod

    original_client = workers_mod.ADBClient
    workers_mod.ADBClient = SlowClient
    try:
        worker = BatteryWorker("dummy", "serial", 1)
        worker.start()
        time.sleep(0.15)
        started = time.monotonic()
        worker.stop()
        assert worker.wait(3000) is True
        assert time.monotonic() - started < 2
        assert cancel_seen == [True]

        worker.set_paused(True)
        worker.start()
        time.sleep(0.2)
        worker.stop()
        assert worker.wait(2000) is True
    finally:
        workers_mod.ADBClient = original_client


def test_metadata_lock_serializes_concurrent_checkpoints(tmp_path):
    session = ChargingSession("并发手机", base_dir=tmp_path)
    session.add_reading(BatteryReading(level=40, plugged="USB", status="充电中", plugged_mask=2))
    errors = []

    def worker_loop(index):
        try:
            for step in range(15):
                session.checkpoint()
                session.active_event["note"] = f"t{index}-{step}"
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=worker_loop, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert errors == []
    data = json.loads(session.metadata_path.read_text(encoding="utf-8"))
    assert data["sample_count"] == 1
    assert not session.metadata_path.with_suffix(".tmp").exists()
    session.finish()


def test_export_session_failure_keeps_previous_output_and_removes_temp(tmp_path, monkeypatch):
    template = resource_path("assets", "templates", "3小时游戏续航模板.xlsx")
    session = RecordingSession(
        "测试机", "", "3小时游戏续航测试", ["a", "b", "c"], template.name, base_dir=tmp_path / "s"
    )
    session.add_reading(BatteryReading(level=90, scale=100))
    session.finish()
    output = tmp_path / "result.xlsx"
    output.write_bytes(b"PREVIOUS_GOOD")

    import battery_logger.exporter as exporter_mod

    real_load = load_workbook

    def flaky_load(path, *args, **kwargs):
        if Path(path).name.startswith(".result.tmp"):
            raise ValueError("simulated verification failure")
        return real_load(path, *args, **kwargs)

    monkeypatch.setattr(exporter_mod, "load_workbook", flaky_load)
    with pytest.raises(ValueError, match="simulated verification failure"):
        export_session(session, output, template)
    assert output.read_bytes() == b"PREVIOUS_GOOD"
    assert not output.with_name(".result.tmp.xlsx").exists()


def test_export_charging_merge_failure_keeps_previous_output(tmp_path, monkeypatch):
    session = ChargingSession("充电机", base_dir=tmp_path / "cs")
    session.add_reading(BatteryReading(level=40, plugged="USB", status="充电中", plugged_mask=2))
    session.finish()
    output = tmp_path / "charge.xlsx"
    output.write_bytes(b"OLD_CHARGE_GOOD")

    import battery_logger.exporter as exporter_mod

    def broken_merge(path, payloads):
        raise RuntimeError("simulated merge crash")

    monkeypatch.setattr(exporter_mod, "merge_template_workbooks", broken_merge)
    with pytest.raises(RuntimeError, match="simulated merge crash"):
        export_charging_session(session, output)
    assert output.read_bytes() == b"OLD_CHARGE_GOOD"
    assert not output.with_name(".charge.tmp.xlsx").exists()


def test_action_workers_tracked_and_closed_window_shows_no_late_popup(tmp_path, monkeypatch):
    window = make_window(tmp_path, monkeypatch)
    popups = []
    monkeypatch.setattr("battery_logger.main_window.QMessageBox.information", lambda *a: popups.append(a))
    monkeypatch.setattr("battery_logger.main_window.QMessageBox.critical", lambda *a: popups.append(a))

    _spin(0.05)
    assert window._action_workers == set()

    def slow_task():
        time.sleep(0.8)
        return "slow-result"

    window.exporting = True
    window._launch_action_worker(slow_task, on_success=window._on_exported, on_failed=window._on_export_failed)
    _spin(0.1)
    assert len(window._action_workers) == 1
    window.close()
    _spin(0.2)
    assert window.exporting is False
    assert popups == []
    assert window._action_workers == set()


def test_action_worker_detaches_when_close_wait_expires(tmp_path, monkeypatch):
    import battery_logger.main_window as mw_mod

    window = make_window(tmp_path, monkeypatch)
    worker = window._launch_action_worker(lambda: (time.sleep(0.5), None)[1])
    _spin(0.05)
    assert worker.isRunning()

    real_monotonic = time.monotonic
    calls = {"n": 0}

    def fake_monotonic():
        calls["n"] += 1
        return real_monotonic() + (100 if calls["n"] > 1 else 0)

    try:
        mw_mod.time.monotonic = fake_monotonic
        window._stop_action_worker()
    finally:
        mw_mod.time.monotonic = real_monotonic

    assert worker.parent() is None
    _spin(0.8)
    assert worker not in mw_mod._DETACHED_THREADS
    window.close()


def test_charging_device_model_fetched_off_gui_thread(tmp_path, monkeypatch):
    monkeypatch.setattr("battery_logger.charging.charging_sessions_root", lambda: tmp_path / "charging_sessions")

    class Sig:
        def connect(self, *_args):
            pass

    class LocalStubWorker:
        def __init__(self, *args, **kwargs):
            self.reading_ready = Sig()
            self.error_occurred = Sig()
            self.recovered = Sig()
            self.checkpoint_due = Sig()
            self.stopped = False

        def start(self):
            pass

        def stop(self):
            self.stopped = True

        def wait(self, timeout=None):
            return True

    monkeypatch.setattr("battery_logger.main_window.BatteryWorker", LocalStubWorker)

    gui_thread_id = threading.get_ident()
    model_thread_ids = []

    class FakeADBClient:
        def __init__(self, *args, **kwargs):
            pass

        def device_model(self, serial):
            model_thread_ids.append(threading.get_ident())
            time.sleep(0.05)
            return "后台读取型号X"

    monkeypatch.setattr("battery_logger.main_window.ADBClient", FakeADBClient)
    window = make_window(tmp_path, monkeypatch)
    window.model_input.setText("")
    window.settings["device_model"] = ""
    window.charge_follow_checkbox.setChecked(False)
    window.mode_tabs.setCurrentIndex(1)

    window.start_charging()
    assert window._charging_model_pending is True
    assert window.charge_session is None

    deadline = time.monotonic() + 3
    while window.charge_session is None and time.monotonic() < deadline:
        QCoreApplication.processEvents()
        time.sleep(0.01)

    assert window.charge_session is not None
    assert window.charge_session.device_model == "后台读取型号X"
    assert model_thread_ids and all(tid != gui_thread_id for tid in model_thread_ids)
    assert window._charging_model_pending is False
    window._finish_charging()
    window.close()


def test_pairing_dialog_close_suppresses_late_success(tmp_path):
    dialog = PairingDialog("dummy-adb")
    results = []
    dialog.connected.connect(lambda *args: results.append(args))
    dialog.show()
    dialog._run(lambda: (time.sleep(0.2), ("192.168.1.8:5555", "M", "ok"))[1], dialog._on_connected)
    _spin(0.05)
    dialog.reject()
    dialog.close()
    dialog.deleteLater()
    _spin(0.5)
    assert results == []


def test_pairing_export_never_breaks_normal_exports(tmp_path):
    session = ChargingSession("正常机", base_dir=tmp_path / "cs2")
    session.add_reading(BatteryReading(level=50, plugged="USB", status="充电中", plugged_mask=2))
    session.add_reading(BatteryReading(level=60, plugged="USB", status="充电中", plugged_mask=2))
    session.finish()
    out = tmp_path / "normal_charge.xlsx"
    export_charging_session(session, out)
    wb = load_workbook(out)
    assert "充电速度曲线" in wb.sheetnames
    wb.close()
