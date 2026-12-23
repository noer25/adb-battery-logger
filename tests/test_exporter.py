import hashlib
from datetime import datetime
from pathlib import Path

import pytest
from openpyxl import load_workbook

from battery_logger.exporter import _excel_datetime, export_charging_session, export_session
from battery_logger.models import BatteryReading
from battery_logger.paths import resource_path
from battery_logger.session import RecordingSession


def file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_export_preserves_template_and_writes_formulas(tmp_path):
    template = resource_path("assets", "templates", "3小时游戏续航模板.xlsx")
    original_hash = file_hash(template)
    session = RecordingSession(
        device_model="测试手机",
        tester="编辑",
        test_type="3小时游戏续航测试",
        stage_names=["1小时休闲游戏", "1小时角色扮演游戏", "1小时开放世界游戏"],
        template_name=template.name,
        base_dir=tmp_path / "sessions",
    )
    for stage, (start, end) in enumerate(((100, 95), (95, 89), (89, 85))):
        session.add_reading(BatteryReading(level=start, scale=100, voltage_mv=4300, temperature_c=30 + stage))
        session.add_reading(BatteryReading(level=end, scale=100, voltage_mv=4200, temperature_c=31 + stage))
        session.end_stage()
        if stage < 2:
            session.start_stage()
    session.finish()

    output = tmp_path / "result.xlsx"
    export_session(session, output, template)
    assert output.exists()
    assert file_hash(template) == original_hash

    wb = load_workbook(output, data_only=False)
    assert wb.sheetnames == ["3小时游戏续航测试", "测试信息", "采集明细", "电量曲线"]
    summary = wb["3小时游戏续航测试"]
    assert summary["B2"].value == "测试机型"
    assert summary["C2"].value == "='测试信息'!B3"
    assert summary["C12"].value == "='测试信息'!E16"
    assert summary["D14"].value == "='测试信息'!D18"
    assert len(summary._charts) == 1
    assert len(wb["电量曲线"]._charts) == 1
    assert wb["采集明细"].max_row == 7
    assert wb["采集明细"]["G2"].value == 1
    assert wb["采集明细"]["G7"].value == 0.85
    assert wb["测试信息"]["E16"].value == '=IF(OR(C16="",D16=""),"",C16-D16)'
    wb.close()


def test_export_clears_example_placeholder_values_below_stages(tmp_path):
    template = resource_path("assets", "templates", "3小时通用续航范例模板.xlsx")
    original_hash = file_hash(template)
    session = RecordingSession(
        device_model="范例验证机",
        tester="编辑",
        test_type="3小时通用续航范例",
        stage_names=["30分钟待机测试", "1小时在线视频播放", "1小时网页浏览", "30分钟高负载游戏"],
        template_name=template.name,
        base_dir=tmp_path / "sessions",
    )
    for stage, (start, end) in enumerate(((100, 99), (99, 92), (92, 82), (82, 67))):
        session.add_reading(BatteryReading(level=start, scale=100))
        session.add_reading(BatteryReading(level=end, scale=100))
        session.end_stage()
        if stage < 3:
            session.start_stage()
    session.finish()

    output = tmp_path / "example_short.xlsx"
    export_session(session, output, template)
    assert file_hash(template) == original_hash
    wb = load_workbook(output, data_only=False)
    summary = wb["3小时通用续航范例"]
    assert summary["B12"].value == "30分钟待机测试"
    assert summary["B15"].value == "30分钟高负载游戏"
    assert summary["C15"].value == "='测试信息'!E19"
    assert summary["B17"].value is None
    wb.close()


def test_excel_datetime_returns_none_for_invalid_text():
    assert _excel_datetime("not-a-date") is None
    assert _excel_datetime(None) is None
    assert _excel_datetime("") is None
    parsed = _excel_datetime("2026-08-01T12:30:00+08:00")
    assert parsed == datetime(2026, 8, 1, 12, 30)


def test_export_reports_missing_template_and_sheet(tmp_path):
    template = resource_path("assets", "templates", "3小时游戏续航模板.xlsx")
    session = RecordingSession(
        device_model="测试手机",
        tester="编辑",
        test_type="3小时游戏续航测试",
        stage_names=["一", "二", "三"],
        template_name=template.name,
        base_dir=tmp_path / "sessions",
    )
    session.add_reading(BatteryReading(level=100, scale=100))
    session.finish()

    with pytest.raises(ValueError, match="找不到模板文件"):
        export_session(session, tmp_path / "result.xlsx", tmp_path / "missing.xlsx")

    session.test_type = "不存在的测试类型"
    with pytest.raises(ValueError, match="找不到名为"):
        export_session(session, tmp_path / "result.xlsx", template)


def test_export_refuses_to_overwrite_template(tmp_path):
    template = resource_path("assets", "templates", "3小时游戏续航模板.xlsx")
    session = RecordingSession(
        device_model="测试手机",
        tester="编辑",
        test_type="3小时游戏续航测试",
        stage_names=["一", "二", "三"],
        template_name=template.name,
        base_dir=tmp_path / "sessions",
    )
    session.add_reading(BatteryReading(level=100, scale=100))
    session.finish()
    try:
        export_session(session, template, template)
    except ValueError as exc:
        assert "不能覆盖" in str(exc)
    else:
        raise AssertionError("不应允许覆盖模板")


def test_export_charging_session_workbook(tmp_path):
    from battery_logger.charging import ChargingSession

    session = ChargingSession("测试手机", "编辑", base_dir=tmp_path / "charging")
    session.add_reading(
        BatteryReading(
            level=40, scale=100, voltage_mv=4000, temperature_c=30.0,
            status="充电中", plugged="USB", charge_counter_uah=1_000_000,
        ),
        details={"cycle_count": 15},
    )
    session.add_reading(
        BatteryReading(
            level=55, scale=100, voltage_mv=4200, temperature_c=33.5,
            status="充电中", plugged="USB", charge_counter_uah=1_500_000,
        )
    )
    session.add_reading(
        BatteryReading(
            level=60, scale=100, voltage_mv=4150, temperature_c=34.0,
            status="充电中", plugged="无线充电", charge_counter_uah=1_600_000,
        )
    )
    session.add_reading(
        BatteryReading(
            level=100, scale=100, voltage_mv=4350, temperature_c=35.0,
            status="已充满", plugged="无线充电", charge_counter_uah=2_000_000,
        )
    )
    session.finish()

    output = tmp_path / "charging.xlsx"
    export_charging_session(session, output)
    assert output.exists()

    wb = load_workbook(output, data_only=False)
    assert wb.sheetnames == ["充电信息", "采集明细", "电量曲线", "充电速度曲线"]
    speed_ws = wb["充电速度曲线"]
    assert speed_ws["B2"].value == "时间"
    assert speed_ws["F2"].value == "电量"
    assert speed_ws["B3"].value == 0
    # 该测试数据中途由 USB 切换为无线充电，曲线取最后一个充电事件（60% → 100%）。
    assert speed_ws["F3"].value == pytest.approx(0.60)
    assert speed_ws["B4"].value == 0
    assert speed_ws["F4"].value == pytest.approx(1.0)
    assert speed_ws["B5"].value is None
    assert speed_ws["F3"].number_format == "0%"
    assert len(speed_ws._charts) == 1
    assert type(speed_ws._charts[0]).__name__ == "ScatterChart"
    assert speed_ws._charts[0].legend is None
    info = wb["充电信息"]
    assert info["A3"].value == "设备型号"
    assert info["B3"].value == "测试手机"
    assert info["B9"].value == 2
    assert info["B10"].value == 4
    assert info["A15"].value == "序号"
    assert info["B16"].value == "有线充电"
    assert info["I16"].value == "充电方式改变"
    assert info["F16"].value == pytest.approx(0.40)
    assert info["G16"].value == pytest.approx(0.60)
    assert info["H16"].value == pytest.approx(0.20)
    assert info["M16"].value == pytest.approx(0.6)
    assert info["B17"].value == "无线充电"
    assert info["I17"].value == "已充满"
    assert info["F17"].value == pytest.approx(0.60)
    assert info["G17"].value == pytest.approx(1.0)
    raw = wb["采集明细"]
    assert raw["A1"].value == "序号"
    assert raw["D2"].value == "是"
    assert raw["G2"].value == pytest.approx(0.40)
    assert raw.max_row == 5
    assert len(wb["电量曲线"]._charts) == 1
    wb.close()


def test_export_charging_session_requires_samples(tmp_path):
    from battery_logger.charging import ChargingSession

    session = ChargingSession("测试手机", base_dir=tmp_path / "charging")
    session.finish()
    with pytest.raises(ValueError, match="没有有效采样"):
        export_charging_session(session, tmp_path / "empty.xlsx")
