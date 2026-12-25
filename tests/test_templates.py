import json
from pathlib import Path

import pytest
from openpyxl import Workbook, load_workbook
from openpyxl.chart import BarChart, Reference
import openpyxl.chart.data_source

from battery_logger.exporter import export_session
from battery_logger.models import BatteryReading
from battery_logger.paths import resource_path
from battery_logger.session import RecordingSession
from battery_logger.templates import BUILTIN_TEMPLATES, TemplateManager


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


def test_delete_custom_template_removes_copy_and_index(tmp_path):
    source_a = make_template(tmp_path / "source_a.xlsx", "自定义续航A")
    source_b = make_template(tmp_path / "source_b.xlsx", "自定义续航B")
    manager = TemplateManager(tmp_path / "templates")
    first = manager.import_template(source_a, display_name="自定义 A")
    second = manager.import_template(source_b, display_name="自定义 B")

    deleted = manager.delete_template(first.template_id)
    assert deleted.template_id == first.template_id
    assert not first.path.exists()
    assert source_a.is_file()
    assert source_b.is_file()
    assert [item.template_id for item in manager.list_templates()] == [
        item["id"] for item in BUILTIN_TEMPLATES
    ] + [second.template_id]
    assert manager.get(second.template_id).template_id == second.template_id
    with pytest.raises(KeyError):
        TemplateManager(tmp_path / "templates").get(first.template_id)
    with pytest.raises(KeyError):
        manager.delete_template(first.template_id)


def test_delete_custom_template_rolls_back_when_index_write_fails(tmp_path, monkeypatch):
    source = make_template(tmp_path / "rollback_source.xlsx")
    storage = tmp_path / "templates"
    manager = TemplateManager(storage)
    custom = manager.import_template(source, display_name="回滚测试模板")
    index_before = manager.index_path.read_bytes()

    def fail_write(**_kwargs):
        raise OSError("模拟磁盘写入失败")

    monkeypatch.setattr(manager, "_write_index", fail_write)
    with pytest.raises(OSError, match="模拟磁盘写入失败"):
        manager.delete_template(custom.template_id)

    assert custom.path.is_file()
    assert list(storage.glob("*.delete")) == []
    assert manager.index_path.read_bytes() == index_before
    assert TemplateManager(storage).get(custom.template_id).display_name == "回滚测试模板"


def test_delete_builtin_template_hides_and_restores_with_settings(tmp_path):
    storage = tmp_path / "templates"
    manager = TemplateManager(storage)
    builtin = manager.list_templates()[1]
    customized = manager.update_template(
        builtin.template_id,
        display_name="游戏专用流程",
        stage_durations_minutes=[20, 30, 40],
        export_options={"raw_samples": False},
    )
    asset_bytes = builtin.path.read_bytes()
    custom = manager.import_template(
        make_template(tmp_path / "custom.xlsx", "保留的自定义"),
        display_name="保留的自定义",
    )

    manager.delete_template(builtin.template_id)
    assert manager.has_hidden_builtins()
    assert builtin.template_id not in {item.template_id for item in manager.list_templates()}
    assert builtin.path.read_bytes() == asset_bytes
    assert custom.template_id in {item.template_id for item in manager.list_templates()}
    with pytest.raises(KeyError):
        manager.get(builtin.template_id)

    other_custom = manager.import_template(
        make_template(tmp_path / "custom2.xlsx", "另一个自定义"),
        display_name="另一个自定义",
    )
    manager.update_template(
        custom.template_id, "保留的自定义", [50, 60], custom.export_options
    )
    assert manager.has_hidden_builtins()
    assert TemplateManager(storage).has_hidden_builtins()
    assert other_custom.template_id in {item.template_id for item in manager.list_templates()}

    assert manager.restore_builtin_templates() == 1
    assert not manager.has_hidden_builtins()
    restored = TemplateManager(storage).get(builtin.template_id)
    assert restored.display_name == customized.display_name
    assert restored.stage_durations_minutes == (20, 30, 40)
    assert restored.export_options["raw_samples"] is False
    assert manager.restore_builtin_templates() == 0

    legacy_dir = tmp_path / "legacy_templates"
    legacy_dir.mkdir()
    (legacy_dir / "index.json").write_text("[]", encoding="utf-8")
    manager_legacy = TemplateManager(legacy_dir)
    with pytest.raises(KeyError):
        manager_legacy.delete_template("builtin_missing")
    legacy_target = BUILTIN_TEMPLATES[0]["id"]
    manager_legacy.delete_template(legacy_target)
    assert json.loads((legacy_dir / "index.json").read_text(encoding="utf-8"))["hidden_builtin_ids"] == [legacy_target]
    assert len(manager_legacy.list_templates()) == 2


def test_delete_template_does_not_unlink_outside_storage(tmp_path):
    storage = tmp_path / "templates"
    storage.mkdir()
    outside = tmp_path / "outside.xlsx"
    outside.write_bytes(make_template(tmp_path / "base.xlsx").read_bytes())
    (storage / "index.json").write_text(
        json.dumps([{
            "id": "custom_escape",
            "test_type": "外部文件",
            "template_name": "../outside.xlsx",
            "stage_names": ["阶段一", "阶段二"],
        }], ensure_ascii=False),
        encoding="utf-8",
    )
    manager = TemplateManager(storage)
    assert manager.get("custom_escape").path.resolve() == outside.resolve()
    manager.delete_template("custom_escape")
    assert outside.is_file()
    assert "custom_escape" not in {item.template_id for item in manager.list_templates()}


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
