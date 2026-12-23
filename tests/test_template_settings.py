import json
import os
import sys
from pathlib import Path

import pytest
from openpyxl import Workbook, load_workbook

from battery_logger.exporter import export_session
from battery_logger.models import BatteryReading
from battery_logger.session import RecordingSession
from battery_logger.templates import (
    DEFAULT_EXPORT_OPTIONS,
    TemplateManager,
    format_duration,
)


def make_template(path: Path, sheet_name: str = "原工作表"):
    wb = Workbook()
    ws = wb.active
    ws.title = sheet_name
    ws["B11"], ws["C11"], ws["D11"] = "项目", "消耗电量", "剩余电量"
    ws["B12"], ws["B13"] = "阶段甲", "阶段乙"
    wb.save(path)
    wb.close()
    return path


def make_session(tmp_path, options=None, durations=None):
    session = RecordingSession(
        device_model="测试机型",
        tester="测试员",
        test_type="原工作表",
        template_display_name="我的模板",
        stage_names=["阶段甲", "阶段乙"],
        stage_durations_minutes=durations,
        export_options=options,
        template_name="模板.xlsx",
        base_dir=tmp_path / "sessions",
    )
    session.add_reading(BatteryReading(level=100, scale=100))
    session.add_reading(BatteryReading(level=95, scale=100))
    session.end_stage()
    session.start_stage()
    session.add_reading(BatteryReading(level=94, scale=100))
    session.add_reading(BatteryReading(level=90, scale=100))
    session.finish()
    return session


def test_import_defaults_and_custom_settings_are_persisted(tmp_path):
    source = make_template(tmp_path / "源模板.xlsx")
    manager = TemplateManager(tmp_path / "templates")
    template = manager.import_template(source)
    assert template.display_name == "源模板"
    assert template.stage_durations_minutes == (60, 60)
    assert template.export_options == DEFAULT_EXPORT_OPTIONS

    updated = manager.update_template(
        template.template_id,
        display_name="新命名",
        stage_durations_minutes=[45, 90],
        export_options={"top_summary": False, "battery_curve": False},
    )
    assert updated.display_name == "新命名"
    assert updated.test_type == "原工作表"
    assert updated.path == template.path
    assert updated.stage_durations_minutes == (45, 90)
    assert updated.export_options["top_summary"] is False
    assert updated.export_options["battery_curve"] is False
    assert updated.export_options["test_info"] is True
    assert updated.export_options["raw_samples"] is True
    reloaded = TemplateManager(tmp_path / "templates").get(template.template_id)
    assert reloaded == updated

    custom = manager.import_template(
        make_template(tmp_path / "另一模板.xlsx", "自定义工作表"),
        display_name="自定义导入",
        stage_durations_minutes=[30, 75],
        export_options={"raw_samples": False, "battery_curve": False},
    )
    assert custom.display_name == "自定义导入"
    assert custom.stage_durations_minutes == (30, 75)
    assert custom.export_options["raw_samples"] is False
    assert TemplateManager(tmp_path / "templates").get(custom.template_id) == custom


def test_builtin_settings_persist_and_restore_from_legacy_list(tmp_path):
    manager = TemplateManager(tmp_path / "templates")
    template = manager.list_templates()[0]
    updated = manager.update_template(
        template.template_id,
        display_name="我的综合测试",
        stage_durations_minutes=[40, 50, 60, 70, 80, 90],
        export_options={"raw_samples": False},
    )
    assert TemplateManager(tmp_path / "templates").get(template.template_id) == updated

    legacy_dir = tmp_path / "legacy"
    legacy_dir.mkdir()
    src = make_template(tmp_path / "legacy.xlsx")
    sheet = src.read_bytes()
    legacy_dir.joinpath("uuid.xlsx").write_bytes(sheet)
    legacy_dir.joinpath("index.json").write_text(
        json.dumps([
            {
                "id": "custom_x",
                "test_type": "原工作表",
                "template_name": "uuid.xlsx",
                "stage_names": ["阶段甲", "阶段乙"],
            }
        ], ensure_ascii=False), encoding="utf-8",
    )
    old = TemplateManager(legacy_dir).get("custom_x")
    assert old.display_name == "原工作表"
    assert old.stage_durations_minutes == (60, 60)
    assert old.export_options == DEFAULT_EXPORT_OPTIONS


def test_invalid_template_settings_are_rejected(tmp_path):
    manager = TemplateManager(tmp_path / "templates")
    first = manager.import_template(make_template(tmp_path / "a.xlsx"))
    with pytest.raises(ValueError, match="不能为空"):
        manager.update_template(first.template_id, "", [60, 60], {})
    with pytest.raises(ValueError, match="1—1440"):
        manager.update_template(first.template_id, "a", [0, 60], {})
    with pytest.raises(ValueError, match="整数分钟"):
        manager.update_template(first.template_id, "a", [1.5, 60], {})
    with pytest.raises(ValueError, match="全部 2 个阶段"):
        manager.update_template(first.template_id, "a", [60], {})
    second = make_template(tmp_path / "b.xlsx")
    second_wb = load_workbook(second)
    second_wb.active.title = "另一名称"
    second_wb.save(second)
    second_wb.close()
    other = manager.import_template(second, display_name="other")
    with pytest.raises(ValueError, match="已存在"):
        manager.update_template(first.template_id, "other", [60, 60], {})
    with pytest.raises(ValueError, match="已存在"):
        manager.update_template(other.template_id, "a", [60, 60], {})
    with pytest.raises(ValueError, match="未知"):
        manager.update_template(other.template_id, "其他", [60, 60], {"secret": False})


def test_duration_formatting_and_session_metadata(tmp_path):
    assert format_duration(60) == "1 小时"
    assert format_duration(75) == "1 小时 15 分钟"
    assert format_duration(20) == "20 分钟"
    session = make_session(tmp_path, options={"top_summary": False}, durations=[45, 35])
    metadata = json.loads(session.metadata_path.read_text(encoding="utf-8"))
    assert metadata["template_display_name"] == "我的模板"
    assert metadata["stage_durations_minutes"] == [45, 35]
    assert session.stage_durations_minutes == (45, 35)
    assert session.export_options["top_summary"] is False
    assert session.export_options["raw_samples"] is True


def test_export_respects_export_information_selection(tmp_path):
    template = make_template(tmp_path / "source.xlsx")
    session = make_session(tmp_path, options={
        "top_summary": False,
        "test_info": False,
        "raw_samples": False,
        "battery_curve": False,
        "template_chart": False,
        "raw_backup_path": False,
    })
    output = tmp_path / "minimal.xlsx"
    export_session(session, output, template)
    wb = load_workbook(output, data_only=False)
    assert wb.sheetnames == ["原工作表"]
    assert wb["原工作表"]["C2"].value is None
    assert wb["原工作表"]["C12"].value == pytest.approx(0.05)
    assert wb["原工作表"]["D12"].value == pytest.approx(0.95)
    assert len(wb["原工作表"]._charts) == 0
    wb.close()

    session = make_session(tmp_path, options={
        "test_info": True,
        "raw_samples": False,
        "battery_curve": False,
        "template_chart": False,
        "raw_backup_path": False,
    })
    output = tmp_path / "info_only.xlsx"
    export_session(session, output, template)
    wb = load_workbook(output, data_only=False)
    assert wb.sheetnames == ["原工作表", "测试信息"]
    assert wb["测试信息"]["B9"].value == 1
    assert wb["测试信息"]["B10"].value == 0.9
    assert wb["测试信息"]["B12"].value is None
    assert wb["原工作表"]["C2"].value == "='测试信息'!B3"
    assert wb["原工作表"]["C12"].value == pytest.approx(0.05)
    assert wb["原工作表"]["D12"].value == pytest.approx(0.95)
    wb.close()

    session = make_session(tmp_path, options={
        "top_summary": False,
        "test_info": False,
        "raw_samples": True,
        "battery_curve": True,
        "template_chart": False,
    })
    output = tmp_path / "raw_and_curve.xlsx"
    export_session(session, output, template)
    wb = load_workbook(output, data_only=False)
    assert wb.sheetnames == ["原工作表", "采集明细", "电量曲线"]
    assert wb["原工作表"]["C12"].value == pytest.approx(0.05)
    assert wb["原工作表"]["D12"].value == pytest.approx(0.95)
    assert len(wb["电量曲线"]._charts) == 1
    wb.close()


def test_export_builtin_chart_keeps_values_when_info_and_raw_disabled(tmp_path):
    from battery_logger.paths import resource_path

    template = resource_path("assets", "templates", "6小时综合续航模板.xlsx")
    names = [
        "1小时本地视频播放",
        "1小时视频通话",
        "1小时短视频浏览",
        "1小时社交浏览",
        "1小时电商浏览",
        "1小时休闲游戏",
    ]
    session = RecordingSession(
        device_model="六小时验证机",
        tester="自动测试",
        test_type="6小时综合续航测试",
        template_display_name="自定义六小时",
        stage_names=names,
        stage_durations_minutes=[40, 50, 60, 70, 80, 90],
        export_options={
            "top_summary": False,
            "test_info": False,
            "raw_samples": False,
            "battery_curve": False,
            "template_chart": True,
            "raw_backup_path": False,
        },
        template_name=template.name,
        base_dir=tmp_path / "sessions",
    )
    for index in range(6):
        session.add_reading(BatteryReading(level=100 - index * 5, scale=100))
        session.add_reading(BatteryReading(level=95 - index * 5, scale=100))
        session.end_stage()
        if index < 5:
            session.start_stage()
    session.finish()
    output = tmp_path / "chart_only.xlsx"
    export_session(session, output, template)
    wb = load_workbook(output, data_only=False)
    assert wb.sheetnames == ["6小时综合续航测试"]
    summary = wb["6小时综合续航测试"]
    assert summary["C12"].value == pytest.approx(0.05)
    assert summary["D12"].value == pytest.approx(0.95)
    assert summary["C17"].value == pytest.approx(0.05)
    assert len(summary._charts) == 1
    wb.close()


def test_export_top_summary_without_test_info_omits_info_sheet(tmp_path):
    template = make_template(tmp_path / "source.xlsx")
    session = make_session(tmp_path, options={
        "top_summary": True,
        "test_info": False,
        "raw_samples": False,
        "battery_curve": False,
        "template_chart": False,
        "raw_backup_path": False,
    })
    output = tmp_path / "summary_only.xlsx"
    export_session(session, output, template)
    wb = load_workbook(output, data_only=False)
    assert wb.sheetnames == ["原工作表"]
    summary = wb["原工作表"]
    assert summary["C2"].value == "测试机型"
    assert summary["C3"].value == "我的模板"
    assert summary["C8"].value == pytest.approx(1.0)
    assert summary["C9"].value == pytest.approx(0.9)
    assert summary["C12"].value == pytest.approx(0.05)
    assert summary["C14"].value is None
    wb.close()


def test_export_curve_without_raw_samples_writes_minimal_chart_source_only(tmp_path):
    template = make_template(tmp_path / "source.xlsx")
    session = make_session(tmp_path, options={
        "top_summary": False,
        "test_info": True,
        "raw_samples": False,
        "battery_curve": True,
        "template_chart": False,
        "raw_backup_path": False,
    })
    output = tmp_path / "curve_only.xlsx"
    export_session(session, output, template)
    wb = load_workbook(output, data_only=False)
    assert wb.sheetnames == ["原工作表", "测试信息", "电量曲线"]
    curve_ws = wb["电量曲线"]
    assert len(curve_ws._charts) == 1
    assert [curve_ws.cell(row=32, column=c).value for c in range(1, 5)] == ["总经过秒", "电量", "采集时间", None]
    assert curve_ws["A33"].value == session.samples[0]["elapsed_seconds"]
    assert curve_ws["B33"].value == pytest.approx(1.0)
    assert curve_ws.max_row == 32 + len(session.samples)
    series = curve_ws._charts[0].series[0]
    assert "'采集明细'" not in series.val.numRef.f
    assert "'电量曲线'" in series.val.numRef.f

    info = wb["测试信息"]
    assert info["B9"].value == pytest.approx(1.0)
    assert info["B10"].value == pytest.approx(0.9)
    assert info["B11"].value == len(session.samples)
    wb.close()
