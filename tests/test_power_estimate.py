import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from battery_logger.charging import ChargingSession
from battery_logger.exporter import export_charging_session
from battery_logger.models import BatteryReading
from battery_logger.power import (
    POWER_MAX_GAP_SECONDS,
    POWER_MIN_POINTS,
    POWER_MIN_SPAN_SECONDS,
    POWER_WINDOW_SECONDS,
    compute_power_series,
    latest_power_watts,
)
from battery_logger.settings import SettingsStore
from battery_logger.templates import TemplateManager

app = QApplication.instance() or QApplication([])
CN = timezone(timedelta(hours=8))
T0 = datetime(2026, 12, 25, 12, 0, 0, tzinfo=CN)


def _iso(seconds: float) -> str:
    return (T0 + timedelta(seconds=seconds)).isoformat()


def _reference_power(samples, i, window_seconds=POWER_WINDOW_SECONDS, min_span=POWER_MIN_SPAN_SECONDS, min_points=POWER_MIN_POINTS, max_gap=POWER_MAX_GAP_SECONDS):
    if not samples[i].get("charging"):
        return 0.0
    ti = datetime.fromisoformat(samples[i]["timestamp"]).timestamp()
    idxs = []
    for j in range(i, -1, -1):
        tj = datetime.fromisoformat(samples[j]["timestamp"]).timestamp()
        if ti - tj > window_seconds:
            break
        if j < i and (not samples[j].get("charging") or not samples[j + 1].get("charging")):
            break
        if j < i:
            tnext = datetime.fromisoformat(samples[j + 1]["timestamp"]).timestamp()
            if tnext - tj > max_gap:
                break
        idxs.append(j)
    pts = [
        (datetime.fromisoformat(samples[j]["timestamp"]).timestamp(), float(samples[j]["charge_counter_uah"]), samples[j]["voltage_mv"] / 1000.0)
        for j in idxs
        if samples[j].get("charge_counter_uah") is not None and samples[j].get("voltage_mv") is not None
    ]
    if len(pts) < min_points or (ti - min(p[0] for p in pts)) < min_span:
        return None
    tm = sum(p[0] for p in pts) / len(pts)
    cm = sum(p[1] for p in pts) / len(pts)
    sxx = sum((p[0] - tm) ** 2 for p in pts)
    sxy = sum((p[0] - tm) * (p[1] - cm) for p in pts)
    if sxx <= 1e-9:
        return None
    current_a = (sxy / sxx) * 3600.0 / 1_000_000.0
    mean_v = sum(p[2] for p in pts) / len(pts)
    return round(max(0.0, mean_v * current_a), 4)


def test_power_series_matches_independent_reference_with_quantized_counters_and_gaps():
    import random

    rng = random.Random(42)
    samples = []
    t = 0.0
    counter = 5_000_000.0
    for i in range(1500):
        dt = rng.choice([1.0, 1.0, 2.0, 45.0, 80.0]) if i in (300, 700) else rng.choice([0.8, 1.2, 2.0])
        t += dt
        charging = (i % 200) < 150
        current_a = 8.0 if charging else -1.5
        counter = max(0, counter + current_a * dt / 3600.0 * 1_000_000.0)
        quant = round(counter / 10_000) * 10_000  # 模拟 10 mAh 一跳的计数器
        samples.append({
            "timestamp": _iso(t),
            "charging": charging,
            "charge_counter_uah": None if rng.random() < 0.03 else int(quant),
            "voltage_mv": None if rng.random() < 0.02 else 4380 + rng.randint(-10, 10),
        })

    got = compute_power_series(samples)
    assert len(got) == len(samples)
    for i in range(len(samples)):
        want = _reference_power(samples, i)
        if want is None:
            assert got[i] is None, f"idx {i}: got {got[i]} expected None"
        else:
            assert got[i] == pytest.approx(want, abs=2e-3), f"idx {i}: got {got[i]} expected {want}"


def test_power_units_warmup_unplug_and_long_horizon_stability():
    # 2 A 电流充电：每秒增加 2/3600 Ah = 555.56 µAh，平均电压 4.4 V -> 8.8 W
    samples = []
    for sec in range(0, 61):
        counter = 1_000_000 + (2.0 * sec / 3600.0) * 1_000_000
        samples.append({"timestamp": _iso(sec), "charging": True, "charge_counter_uah": counter, "voltage_mv": 4400})
    assert compute_power_series(samples[:5])[-1] is None  # 前 4 秒不足最小跨度
    assert latest_power_watts(samples) == pytest.approx(8.8, rel=0.02)

    samples.append({"timestamp": _iso(62), "charging": False, "charge_counter_uah": samples[-1]["charge_counter_uah"], "voltage_mv": 4400})
    assert compute_power_series(samples)[-1] == 0.0
    assert latest_power_watts(samples) == 0.0

    # 6 小时连续充电测试跨越多次内部零点重定后仍稳定（10 A × 4.5 V = 45 W）
    long_samples = [
        {"timestamp": _iso(s), "charging": True, "charge_counter_uah": int(3_000_000 + 10 * s / 3600 * 1e6), "voltage_mv": 4500}
        for s in range(0, 6 * 3600, 5)
    ]
    long_series = compute_power_series(long_samples)
    assert long_series[-1] == pytest.approx(45.0, rel=0.01)
    assert long_series[2000] == pytest.approx(45.0, rel=0.01)


def test_power_card_curve_and_excel_integration(tmp_path, monkeypatch):
    import battery_logger.charging as charging_mod
    from battery_logger.main_window import MainWindow

    clock = {"t": T0}
    monkeypatch.setattr(charging_mod, "now_cn", lambda: clock["t"])
    monkeypatch.setattr("battery_logger.session.sessions_root", lambda: tmp_path / "sessions")
    monkeypatch.setattr(charging_mod, "charging_sessions_root", lambda: tmp_path / "charging_sessions")
    monkeypatch.setattr("battery_logger.main_window.SettingsStore", lambda: SettingsStore(tmp_path / "settings.json"))
    monkeypatch.setattr("battery_logger.main_window.TemplateManager", lambda: TemplateManager(tmp_path / "templates"))

    class Sig:
        def connect(self, *a):
            pass

    class StubWorker:
        def __init__(self, *a, **k):
            self.reading_ready = Sig()
            self.error_occurred = Sig()
            self.recovered = Sig()
            self.checkpoint_due = Sig()

        def start(self):
            pass

        def stop(self):
            pass

        def wait(self, t=None):
            return True

    monkeypatch.setattr("battery_logger.main_window.BatteryWorker", StubWorker)
    window = MainWindow()
    try:
        window.adb_path = str(tmp_path / "adb.exe")
        window.serial = "127.0.0.1:5555"
        window.model_input.setText("测试功率机")
        window.mode_tabs.setCurrentIndex(1)
        window.charge_follow_checkbox.setChecked(False)
        window.charge_auto_stop_checkbox.setChecked(False)
        window.start_charging()

        # 0–100 秒每 2 秒采样一次，5 A 充电，电压 4400 mV -> 约 22 W
        for step in range(0, 101, 2):
            clock["t"] = T0 + timedelta(seconds=step)
            counter = 2_000_000 + int(5.0 * step / 3600.0 * 1_000_000)
            window.on_charge_reading(BatteryReading(
                level=40, scale=100, voltage_mv=4400, temperature_c=31.0,
                status="充电中", plugged="USB", plugged_mask=2, charge_counter_uah=counter,
            ))
            if step < 24:
                assert window.charge_power_value.text() == "—"
        assert window.charge_power_card.unit_label.text() == "W"
        assert float(window.charge_power_value.text()) == pytest.approx(22.0, rel=0.05)
        assert window.charge_plot_widget.getPlotItem().getAxis("left").labelText == "充电功率 (W)"
        _x, y = window.charge_curve.getData()
        finite_y = [float(v) for v in y if v == v]
        assert finite_y[-1] == pytest.approx(22.0, rel=0.05)

        # 下拉切回电压仍然可用
        window.charge_metric_combo.setCurrentIndex(2)
        assert window.charge_plot_widget.getPlotItem().getAxis("left").labelText == "电压 (V)"
        _vx, vy = window.charge_curve.getData()
        assert float(vy[-1]) == pytest.approx(4.4)

        # 停止供电（不拔线未连接电源？用未连接电源但自动停止关闭）：功率卡显示 0 W
        clock["t"] = T0 + timedelta(seconds=102)
        window.on_charge_reading(BatteryReading(
            level=40, scale=100, voltage_mv=4300, status="放电中", plugged="未连接电源", plugged_mask=0, charge_counter_uah=counter,
        ))
        assert window.charge_power_value.text() == "0.0"
        window._finish_charging()

        out = tmp_path / "charge_power.xlsx"
        export_charging_session(window.charge_session, out)
        wb = load_workbook(out)
        raw = wb["采集明细"]
        assert raw["N1"].value == "电池侧估算功率 (W)"
        assert raw["N1"].comment is not None
        assert raw["H2"].value == 4400  # 原电压列保留
        assert raw.auto_filter.ref == f"A1:N{raw.max_row}"
        assert raw["N2"].value is None  # 起步积累期不写假值
        numeric_powers = [raw.cell(row=r, column=14).value for r in range(2, raw.max_row) if isinstance(raw.cell(row=r, column=14).value, (int, float))]
        assert numeric_powers and max(numeric_powers) == pytest.approx(22.0, rel=0.05)
        assert raw.cell(row=raw.max_row, column=14).value == 0  # 最后一条未充电为 0
        wb.close()
    finally:
        if window.charge_session and window.charge_session.active:
            window._finish_charging()
        window.close()
