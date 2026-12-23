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


def test_parse_charging_stats_extracts_known_fields():
    from battery_logger.adb import parse_charging_stats

    output = """
    Charging stats:
      start time: 1700000000000
      latest end time: 1700003600000
      charge full: 5000000
      cycle count: 123
      battery current: -450000
    """
    stats = parse_charging_stats(output)
    assert stats["start_time_ms"] == 1700000000000
    assert stats["latest_end_time_ms"] == 1700003600000
    assert stats["charge_full_uah"] == 5000000
    assert stats["cycle_count"] == 123
    assert stats["battery_current_ua"] == -450000
    assert parse_charging_stats("unknown output") == {}


def test_read_charging_stats_returns_empty_on_error_or_unsupported():
    from battery_logger.adb import ADBClient

    client = ADBClient("dummy-adb")
    monkeypatch_run = lambda args, timeout=20: (_ for _ in ()).throw(ADBError("boom"))
    client.run = monkeypatch_run
    assert client.read_charging_stats("serial") == {}

    outputs = iter(["Can't find service: battery", "Unknown command: get-charging-stats"])
    client.run = lambda args, timeout=20: next(outputs)
    assert client.read_charging_stats("serial") == {}
    assert client.read_charging_stats("serial") == {}


def test_parse_battery_dump_does_not_turn_missing_power_info_into_unplugged():
    missing = parse_battery_dump("Current Battery Service state:\n  level: 50\n  status: 3")
    assert missing.plugged == "未知"
    assert missing.plugged_mask is None

    explicit_zero = parse_battery_dump("Current Battery Service state:\n  level: 50\n  plugged: 0")
    assert explicit_zero.plugged == "未连接电源"
    assert explicit_zero.plugged_mask == 0

    ac_from_booleans = parse_battery_dump("Current Battery Service state:\n  AC powered: true\n  USB powered: false")
    assert ac_from_booleans.plugged_mask == 1
    assert ac_from_booleans.plugged == "交流电源"
