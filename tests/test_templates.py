from pathlib import Path

import pytest
from openpyxl import Workbook, load_workbook
from openpyxl.chart import BarChart, Reference
import openpyxl.chart.data_source

from battery_logger.exporter import export_session
from battery_logger.models import BatteryReading
from battery_logger.paths import resource_path
from battery_logger.session import RecordingSession
from battery_logger.templates import TemplateManager


def make_template(path: Path, title: str = "自定义续航测试", stages=("阶段一", "阶段二")) -> Path:
    wb = Workbook()
    ws = wb.active
    ws.title = title
    ws["B11"] = "项目"
    ws["C11"] = "消耗电量"
    ws["D11"] = "剩余电量"
    for row, stage in enumerate(stages, 12):
        ws.cell(row=row, column=2, value=stage)
    wb.save(path)
    wb.close()
    return path


def make_ascii_template(path: Path, title: str = "Custom Test", stages=("S1", "S2")) -> Path:
    wb = Workbook()
    ws = wb.active
    ws.title = title
    ws["B11"] = "项目"
    ws["C11"] = "消耗电量"
    ws["D11"] = "剩余电量"
    for row, stage in enumerate(stages, 12):
        ws.cell(row=row, column=2, value=stage)
    wb.save(path)
    wb.close()
    return path


def test_builtin_templates_and_download(tmp_path):
    manager = TemplateManager(tmp_path / "templates")
    templates = manager.list_templates()
    assert len(templates) == 3
    assert all(template.built_in for template in templates)
    for template in templates:
        test_type, stage_names = manager.inspect_template(template.path)
        assert test_type == template.test_type
        assert stage_names == list(template.stage_names)

    example = templates[2]
    assert example.template_id == "builtin_example_3h"
    assert example.test_type == "3小时通用续航范例"
    assert example.template_name == "3小时通用续航范例模板.xlsx"
    assert example.stage_names == ("30分钟待机测试", "1小时在线视频播放", "1小时网页浏览", "30分钟高负载游戏")

    destination = tmp_path / "下载的空白模板.xlsx"
    manager.download_template(templates[0], destination)
    assert destination.read_bytes() == templates[0].path.read_bytes()


def test_import_template_is_copied_and_persistent(tmp_path):
    source = make_template(tmp_path / "source.xlsx")
    original = source.read_bytes()
    manager = TemplateManager(tmp_path / "templates")
    imported = manager.import_template(source)

    assert imported.test_type == "自定义续航测试"
    assert imported.stage_names == ("阶段一", "阶段二")
    assert imported.path.parent == manager.storage_dir
    assert source.read_bytes() == original
    reloaded = TemplateManager(tmp_path / "templates").get(imported.template_id)
    assert reloaded.path == imported.path
    assert reloaded.stage_names == imported.stage_names


def test_import_rejects_chart_referencing_missing_stages(tmp_path):
    path = make_ascii_template(tmp_path / "source.xlsx", stages=("S1", "S2", "S3"))
    wb = load_workbook(path)
    ws = wb.active
    ws["C12"], ws["C13"], ws["C14"], ws["C15"] = 0.1, 0.1, 0.1, 0.1
    chart = BarChart()
    chart.add_data(Reference(ws, min_col=3, min_row=12, max_row=15), titles_from_data=False)
    # openpyxl 默认把分类写成 numRef，图表保存后由 set_categories 生成引用。
    chart.set_categories(Reference(ws, min_col=2, min_row=12, max_row=15))
    ws.add_chart(chart, "F2")
    wb.save(path)
    wb.close()

    manager = TemplateManager(tmp_path / "templates")
    with pytest.raises(ValueError, match="图表"):
        manager.import_template(path)


def test_import_rejects_invalid_or_duplicate_template(tmp_path):
    manager = TemplateManager(tmp_path / "templates")
    invalid = tmp_path / "invalid.xlsx"
    wb = Workbook()
    wb.save(invalid)
    wb.close()
    with pytest.raises(ValueError, match="模板结构不兼容"):
        manager.import_template(invalid)

    source = make_template(tmp_path / "source.xlsx")
    manager.import_template(source)
    with pytest.raises(ValueError, match="已存在"):
        manager.import_template(source)


def test_export_imported_template_without_original_chart(tmp_path):
    manager = TemplateManager(tmp_path / "templates")
    template = manager.import_template(make_template(tmp_path / "source.xlsx"))
    session = RecordingSession(
        device_model="自定义测试机",
        tester="编辑",
        test_type=template.test_type,
        stage_names=list(template.stage_names),
        template_name=template.template_name,
        template_path=template.path,
        base_dir=tmp_path / "sessions",
    )
    session.add_reading(BatteryReading(level=100, scale=100))
    session.add_reading(BatteryReading(level=96, scale=100))
    session.end_stage()
    session.start_stage()
    session.add_reading(BatteryReading(level=96, scale=100))
    session.add_reading(BatteryReading(level=91, scale=100))
    session.end_stage()
    session.finish()

    output = tmp_path / "custom_result.xlsx"
    export_session(session, output, template.path)
    wb = load_workbook(output, data_only=False)
    assert wb.sheetnames == ["自定义续航测试", "测试信息", "采集明细", "电量曲线"]
    assert wb["自定义续航测试"]["C12"].value == "='测试信息'!E16"
    assert wb["自定义续航测试"]["D13"].value == "='测试信息'!D17"
    assert len(wb["电量曲线"]._charts) == 1
    assert session.template_path == str(template.path.resolve())
    wb.close()


def chart_title_text(chart) -> str:
    return "".join(run.t for paragraph in chart.title.tx.rich.p for run in (paragraph.r or []))


def test_export_example_template_keeps_chart_and_overrides_sample_values(tmp_path):
    template = resource_path("assets", "templates", "3小时通用续航范例模板.xlsx")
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

    output = tmp_path / "example_result.xlsx"
    export_session(session, output, template)
    wb = load_workbook(output, data_only=False)
    assert wb.sheetnames == ["3小时通用续航范例", "测试信息", "采集明细", "电量曲线"]
    summary = wb["3小时通用续航范例"]
    assert summary["C12"].value == "='测试信息'!E16"
    assert summary["D15"].value == "='测试信息'!D19"
    assert len(summary._charts) == 1
    chart = summary._charts[0]
    assert chart_title_text(chart) == "范例验证机 3小时通用续航范例"
    assert len(chart.ser) == 2
    assert [series.cat.strRef.f for series in chart.ser] == ["'3小时通用续航范例'!$B$12:$B$15"] * 2
    assert [series.val.numRef.f for series in chart.ser] == [
        "'3小时通用续航范例'!$C$12:$C$15",
        "'3小时通用续航范例'!$D$12:$D$15",
    ]
    assert len(wb["电量曲线"]._charts) == 1
    wb.close()
