from pathlib import Path

from openpyxl import load_workbook

from battery_logger.exporter import export_session
from battery_logger.models import BatteryReading
from battery_logger.paths import resource_path
from battery_logger.session import RecordingSession


def test_export_six_hour_template(tmp_path):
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
        stage_names=names,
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
    output = tmp_path / "six_hour.xlsx"
    export_session(session, output, template)

    wb = load_workbook(output, data_only=False)
    summary = wb["6小时综合续航测试"]
    assert summary["C12"].value == "='测试信息'!E16"
    assert summary["D17"].value == "='测试信息'!D21"
    assert wb["采集明细"].max_row == 13
    assert len(summary._charts) == 1
    assert len(wb["电量曲线"]._charts) == 1
    wb.close()
