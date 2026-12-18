import sys
import time
import uuid
from pathlib import Path

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from battery_logger.exporter import export_session
from battery_logger.models import BatteryReading
from battery_logger.paths import resource_path
from battery_logger.session import RecordingSession


names = [
    "1小时本地视频播放",
    "1小时视频通话",
    "1小时短视频浏览",
    "1小时社交浏览",
    "1小时电商浏览",
    "1小时休闲游戏",
]
started = time.perf_counter()
session = RecordingSession(
    device_model="压力验证机",
    tester="自动测试",
    test_type="6小时综合续航测试",
    stage_names=names,
    template_name="6小时综合续航模板.xlsx",
    base_dir=ROOT / "artifacts" / "load_sessions" / uuid.uuid4().hex,
)
for stage in range(6):
    for index in range(3600):
        level = max(0, 100 - stage * 5 - (1 if index >= 1800 else 0))
        session.add_reading(BatteryReading(
            level=level,
            scale=100,
            voltage_mv=4300 - stage * 20,
            temperature_c=30 + stage * 0.5,
            status="放电中",
            plugged="未连接电源",
            health="良好",
        ))
    session.end_stage()
    if stage < 5:
        session.start_stage()
session.finish()
output = ROOT / "artifacts" / "6小时综合续航_21600条压力验证.xlsx"
export_session(session, output, resource_path("assets", "templates", session.template_name))
wb = load_workbook(output, read_only=True, data_only=False)
assert wb["采集明细"].max_row == 21601
wb.close()
elapsed = time.perf_counter() - started
print(f"采样数={len(session.samples)}，导出耗时={elapsed:.2f}秒，文件大小={output.stat().st_size}字节")
print(output)
