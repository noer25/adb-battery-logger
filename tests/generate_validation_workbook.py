import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from battery_logger.exporter import export_session
from battery_logger.models import BatteryReading
from battery_logger.session import RecordingSession
from battery_logger.paths import resource_path


artifacts = ROOT / "artifacts"
artifacts.mkdir(exist_ok=True)
session = RecordingSession(
    device_model="模拟验证机",
    tester="自动测试",
    test_type="3小时游戏续航测试",
    stage_names=["1小时休闲游戏", "1小时角色扮演游戏", "1小时开放世界游戏"],
    template_name="3小时游戏续航模板.xlsx",
    base_dir=artifacts / "validation_sessions" / uuid.uuid4().hex,
)
for stage, (start, end) in enumerate(((100, 95), (95, 89), (89, 85))):
    session.add_reading(BatteryReading(level=start, scale=100, voltage_mv=4300, temperature_c=30 + stage))
    session.add_reading(BatteryReading(level=end, scale=100, voltage_mv=4200, temperature_c=31 + stage))
    session.end_stage()
    if stage < 2:
        session.start_stage()
session.finish()
output = artifacts / "3小时游戏续航_模拟验证.xlsx"
export_session(session, output, resource_path("assets", "templates", session.template_name))
print(output)
