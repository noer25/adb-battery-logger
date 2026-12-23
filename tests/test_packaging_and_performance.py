import importlib.util
import os
import random
import subprocess
import sys
import zipfile
from datetime import timedelta
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from battery_logger.charging import ChargingSession
from battery_logger.exporter import export_session
from battery_logger.models import BatteryReading
from battery_logger.paths import resource_path
from battery_logger.session import RecordingSession
from battery_logger.settings import SettingsStore
from battery_logger.speed_curve import CN_TIMEZONE, event_curve_nodes
from battery_logger.templates import TemplateManager
from battery_logger.workers import BatteryWorker

app = QApplication.instance() or QApplication([])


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


def test_event_curve_nodes_bisect_matches_linear_reference():
    import battery_logger.speed_curve as sc

    def reference(samples, start_time, start_level, end_time=None, end_level=None, interval_seconds=300):
        start_ts = sc.parse_curve_time(start_time)
        end_ts = sc.parse_curve_time(end_time) if end_time is not None else None
        observations = []
        for sample in samples:
            if start_ts is not None and not sample.get("charging"):
                continue
            level = sample.get("level")
            ts = sc.parse_curve_time(sample.get("timestamp"))
            if level is None or ts is None or (start_ts is not None and ts < start_ts):
                continue
            observations.append((ts, float(level)))
        if end_ts is not None and end_level is not None:
            observations.append((end_ts, float(end_level)))
        observations.sort(key=lambda item: item[0])
        if start_ts is None:
            if not observations:
                return []
            start_ts = observations[0][0]
        origin_level = float(start_level) if start_level is not None else observations[0][1]
        if end_ts is None:
            end_ts = max(start_ts, observations[-1][0]) if observations else start_ts
        end_ts = max(end_ts, start_ts)
        duration = max(0.0, end_ts - start_ts)
        interval_minutes = interval_seconds / 60

        def level_at(target):
            current = origin_level
            for ts, level in observations:
                if ts <= target + 1e-6:
                    current = level
                else:
                    break
            return current

        nodes = [{"minutes": 0, "level": origin_level, "final": False}]
        index = 1
        while index * interval_seconds < duration - 1e-6:
            nodes.append({"minutes": sc._node_minutes(index, interval_minutes), "level": level_at(start_ts + index * interval_seconds), "final": False})
            index += 1
        last_minutes = round(duration / 60, 3)
        last_minutes = int(last_minutes) if float(last_minutes).is_integer() else last_minutes
        end_val = float(end_level) if end_level is not None else level_at(end_ts)
        if duration > 0 or end_level is not None:
            nodes.append({"minutes": last_minutes, "level": end_val, "final": True})
        return nodes

    rng = random.Random(20261223)
    t0 = __import__("datetime").datetime(2026, 12, 23, 10, 0, 0, tzinfo=CN_TIMEZONE)
    for trial in range(40):
        samples = []
        for _ in range(rng.randint(10, 200)):
            minute = round(rng.uniform(-10, 200), 3)
            ts = (t0 + timedelta(minutes=minute)).isoformat()
            samples.append({
                "timestamp": ts,
                "level": rng.choice([None, round(rng.uniform(10, 100), 2)]),
                "charging": rng.random() > 0.2,
            })
        start_time = t0.isoformat()
        end_minutes = rng.choice([0, 5, 10, 12.34, 104.99, 105.0, 105.01, 130, 200])
        end_time = (t0 + timedelta(minutes=end_minutes)).isoformat()
        got = event_curve_nodes(samples, start_time, 20, end_time, 88.5)
        want = reference(samples, start_time, 20, end_time, 88.5)
        assert got == want, f"trial {trial} duration {end_minutes}"


def test_realtime_curves_downsample_and_speed_labels_reused(tmp_path, monkeypatch):
    monkeypatch.setattr("battery_logger.charging.charging_sessions_root", lambda: tmp_path / "cs_root")
    window = make_window(tmp_path, monkeypatch)
    assert window.curve.opts.get("autoDownsample") is True
    assert window.curve.opts.get("downsampleMethod") == "peak"
    assert window.charge_curve.opts.get("autoDownsample") is True
    assert window.charge_curve.opts.get("downsampleMethod") == "peak"

    cs = ChargingSession("曲线机", base_dir=tmp_path / "cs")
    cs.add_reading(BatteryReading(level=40, scale=100, status="充电中", plugged="USB", plugged_mask=2))
    cs.add_reading(BatteryReading(level=41, scale=100, status="充电中", plugged="USB", plugged_mask=2))
    window.charge_session = cs
    window.refresh_charge_speed_curve()
    labels_before = list(window.charge_speed_labels)
    assert len(labels_before) >= 1

    cs.add_reading(BatteryReading(level=42, scale=100, status="充电中", plugged="USB", plugged_mask=2))
    window.refresh_charge_speed_curve()
    assert window.charge_speed_labels == labels_before
    window.refresh_charge_speed_curve()
    assert window.charge_speed_labels == labels_before
    cs.finish()
    window.close()


def test_discharge_stage_pause_pauses_and_resumes_worker(tmp_path, monkeypatch):
    class PassiveWorker(BatteryWorker):
        def run(self):
            return None

    monkeypatch.setattr("battery_logger.main_window.BatteryWorker", PassiveWorker)
    window = make_window(tmp_path, monkeypatch)
    window.start_test()
    worker = window.worker
    assert worker is not None and worker._paused is False

    window.on_reading(BatteryReading(level=90, scale=100, status="放电中"))
    window.session._stage_started_monotonic -= 10
    monkeypatch.setattr(window, "_show_alert", lambda *a: None)
    monkeypatch.setattr(window, "_flash_taskbar", lambda *a: None)
    window.end_current_stage()
    assert window.session.stage_active is False
    assert worker._paused is True

    window.start_next_stage()
    assert window.session.stage_active is True
    assert worker._paused is False
    window._finish_session()
    assert worker.isRunning() is False
    window.close()


def test_data_root_falls_back_to_localappdata_when_primary_unwritable(tmp_path, monkeypatch):
    import battery_logger.paths as paths

    primary_runtime = tmp_path / "readonly_runtime"
    localappdata = tmp_path / "LocalAppData"
    monkeypatch.setattr(paths, "runtime_root", lambda: primary_runtime)
    monkeypatch.setattr(paths, "_DATA_ROOT_CACHE", None)
    monkeypatch.setenv("LOCALAPPDATA", str(localappdata))

    real_check = paths._is_writable_dir
    primary_data = primary_runtime / "battery_data"

    def fake_check(path):
        if path == primary_data:
            return False
        return real_check(path)

    monkeypatch.setattr(paths, "_is_writable_dir", fake_check)
    resolved = paths.data_root()
    assert resolved == localappdata / paths.APP_NAME / "battery_data"
    assert resolved.is_dir()
    assert paths.data_root() == resolved  # 进程内缓存一致


def test_package_source_zip_contains_only_runtime_adb_files(tmp_path, monkeypatch):
    import package_source

    out = tmp_path / "source.zip"
    monkeypatch.setattr(package_source, "OUTPUT", out)
    package_source.main()
    with zipfile.ZipFile(out) as z:
        names = set(z.namelist())
    assert "requirements.txt" in names and "requirements-dev.txt" in names and "app.py" in names
    assert "vendor/platform-tools/adb.exe" in names
    assert "vendor/platform-tools/AdbWinApi.dll" in names
    assert "vendor/platform-tools/fastboot.exe" not in names
    assert "vendor/platform-tools/sqlite3.exe" not in names
    assert all(".git/" not in n and "battery_data/" not in n and "__pycache__" not in n and ".pytest_cache" not in n for n in names)

    monkeypatch.setattr(package_source, "ROOT", tmp_path / "empty_root")
    monkeypatch.setattr(package_source, "OUTPUT", tmp_path / "should_not_exist.zip")
    with pytest.raises(FileNotFoundError):
        package_source.main()


def test_qa_validation_workbook_passes_on_fresh_openpyxl_export(tmp_path):
    template = resource_path("assets", "templates", "3小时游戏续航模板.xlsx")
    session = RecordingSession(
        "验证机", "测试员", "3小时游戏续航测试", ["阶段一", "阶段二", "阶段三"],
        template.name, base_dir=tmp_path / "sessions",
    )
    for stage, (start, end) in enumerate(((100, 95), (95, 89), (89, 85))):
        session.add_reading(BatteryReading(level=start, scale=100))
        session.add_reading(BatteryReading(level=end, scale=100))
        session.end_stage()
        if stage < 2:
            session.start_stage()
    session.finish()
    workbook_path = tmp_path / "qa_input.xlsx"
    export_session(session, workbook_path, template)

    script_path = ROOT / "tests" / "qa_validation_workbook.py"
    spec = importlib.util.spec_from_file_location("qa_validation_workbook", script_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    result = module.verify_workbook(workbook_path)
    assert result["stages"] == 3
    assert result["excel_cached_values_checked"] is False

    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    completed = subprocess.run(
        [sys.executable, str(script_path), str(workbook_path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        cwd=str(tmp_path), env=env, timeout=30,
    )
    assert completed.returncode == 0, completed.stderr
