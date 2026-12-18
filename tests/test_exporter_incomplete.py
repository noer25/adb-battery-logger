from openpyxl import load_workbook

from battery_logger.exporter import export_session
from battery_logger.models import BatteryReading
from battery_logger.paths import resource_path
from battery_logger.session import RecordingSession


def test_incomplete_export_uses_blank_cells_for_unstarted_stages(tmp_path):
    template = resource_path("assets", "templates", "3小时游戏续航模板.xlsx")
    session = RecordingSession(
        device_model="提前结束验证机",
        tester="自动测试",
        test_type="3小时游戏续航测试",
        stage_names=["1小时休闲游戏", "1小时角色扮演游戏", "1小时开放世界游戏"],
        template_name=template.name,
        base_dir=tmp_path / "sessions",
    )
    session.add_reading(BatteryReading(level=67, scale=100))
    session.finish()
    output = tmp_path / "incomplete.xlsx"
    export_session(session, output, template)

    wb = load_workbook(output, data_only=False)
    summary = wb["3小时游戏续航测试"]
    info = wb["测试信息"]
    assert summary["C12"].value == "='测试信息'!E16"
    assert summary["D12"].value == "='测试信息'!D16"
    assert summary["C13"].value is None
    assert summary["D13"].value is None
    assert summary["C14"].value is None
    assert summary["D14"].value is None
    assert info["C17"].value is None
    assert info["E17"].value is None
    assert info["H17"].value == "未开始"
    wb.close()
