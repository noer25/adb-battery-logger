import hashlib
from datetime import datetime
from pathlib import Path

import pytest
from openpyxl import load_workbook

from battery_logger.exporter import _excel_datetime, export_session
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
