import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from battery_logger.adb import ADBClient


if len(sys.argv) != 2:
    raise SystemExit("用法：python tests/device_smoke.py 手机IP:连接端口")
serial = sys.argv[1]
client = ADBClient(ROOT / "vendor" / "platform-tools" / "adb.exe")
print(f"设备内部型号：{client.device_model(serial)}")
for index in range(3):
    reading = client.read_battery(serial)
    assert reading.level is not None
    assert reading.voltage_mv is not None
    assert reading.temperature_c is not None
    print(
        f"第 {index + 1} 次：电量={reading.level}%，电压={reading.voltage_mv / 1000:.3f}V，"
        f"温度={reading.temperature_c:.1f}°C，状态={reading.status}，"
        f"电源={reading.plugged}，健康={reading.health}，技术={reading.technology}"
    )
    if index < 2:
        time.sleep(1)
print("真机连续采集验证通过。")
