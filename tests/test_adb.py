import pytest

from battery_logger.adb import ADBError, parse_battery_dump, validate_address
from battery_logger.models import health_label


SAMPLE_DUMP = """
Current Battery Service state:
  AC powered: false
  USB powered: true
  Wireless powered: false
  status: 2
  health: 2
  present: true
  level: 87
  scale: 100
  voltage: 4312
  temperature: 325
  technology: Li-ion
  charge counter: 3456000
"""


def test_parse_battery_dump():
    reading = parse_battery_dump(SAMPLE_DUMP)
    assert reading.level == 87
    assert reading.scale == 100
    assert reading.battery_fraction == pytest.approx(0.87)
    assert reading.voltage_mv == 4312
    assert reading.temperature_c == pytest.approx(32.5)
    assert reading.status == "充电中"
    assert reading.health == "良好"
    assert reading.plugged == "USB"
    assert reading.technology == "Li-ion"
    assert reading.charge_counter_uah == 3456000


def test_parse_missing_values_without_inventing_data():
    reading = parse_battery_dump("Current Battery Service state:\n  level: 51")
    assert reading.level == 51
    assert reading.voltage_mv is None
    assert reading.temperature_c is None
    assert reading.status == "未知"


def test_unknown_health_code_is_not_collapsed():
    assert health_label(6) == "未指明故障"
    assert health_label(99) == "未知（99）"


def test_validate_address():
    assert validate_address(" 192.168.1.8:5555 ") == "192.168.1.8:5555"
    with pytest.raises(ADBError):
        validate_address("192.168.1.8")
    with pytest.raises(ADBError):
        validate_address("192.168.1.8:70000")
