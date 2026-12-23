import json
from datetime import timedelta
from pathlib import Path

import pytest

from battery_logger.charging import (
    ChargingSession,
    find_resumable_session,
    format_charge_duration,
    is_charging,
    power_mode,
)
from battery_logger.models import BatteryReading


def make_reading(
    level=50,
    status="充电中",
    plugged="USB",
    voltage_mv=4200,
    temperature_c=31.0,
    counter=1_000_000,
):
    return BatteryReading(
        level=level,
        scale=100,
        voltage_mv=voltage_mv,
        temperature_c=temperature_c,
        status=status,
        plugged=plugged,
        charge_counter_uah=counter,
    )


def test_power_mode_and_is_charging():
    assert power_mode("USB") == "wired"
    assert power_mode("交流电源") == "wired"
    assert power_mode("无线充电") == "wireless"
    assert power_mode("底座充电") == "dock"
    assert power_mode("USB + 无线充电") == "wireless"
    assert power_mode("未连接电源") is None
    assert power_mode("其他（3）") is None
    assert power_mode("Unknown") == "other"

    assert is_charging("充电中", "USB") is True
    assert is_charging("已充满", "USB") is False
    assert is_charging("未充电", "USB") is False
    assert is_charging("放电中", "USB") is False
    assert is_charging("充电中", "未连接电源") is False


def test_format_charge_duration():
    assert format_charge_duration(None) == "—"
    assert format_charge_duration(0) == "00:00:00"
    assert format_charge_duration(3661.4) == "01:01:01"


def test_charging_event_splits_and_summarises(tmp_path):
    session = ChargingSession("测试手机", "编辑", base_dir=tmp_path)
    assert session.add_reading(make_reading(level=50, plugged="未连接电源", status="放电中")) == {}
    assert session.active_event is None

    started = session.add_reading(make_reading(level=51, counter=1_000_000))
    assert started["event_started"]["mode"] == "wired"
    assert started["event_started"]["start_level"] == 51
    assert "event_finished" not in started

    session.add_reading(make_reading(level=60, counter=1_500_000, voltage_mv=4350, temperature_c=34.5))
    # 切换为无线充电：结算有线事件，并立即开始无线事件
    changed = session.add_reading(make_reading(level=61, plugged="无线充电", counter=1_600_000))
    assert changed["event_finished"]["outcome"] == "mode_changed"
    assert changed["event_finished"]["added_percentage_points"] == 10
    assert changed["event_finished"]["duration_seconds"] is not None
    assert changed["event_finished"]["estimated_charge_ah"] == pytest.approx(0.6)
    assert changed["event_started"]["mode"] == "wireless"

    full = session.add_reading(make_reading(level=100, status="已充满", plugged="无线充电", counter=2_000_000))
    event = full["event_finished"]
    assert event["outcome"] == "full"
    assert event["end_level"] == 100
    assert session.active_event is None

    session.finish()
    assert session.status == "stopped"
    assert len(session.events) == 2
    lines = session.samples_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 5
    metadata = json.loads(session.metadata_path.read_text(encoding="utf-8"))
    assert metadata["kind"] == "charging"
    assert metadata["status"] == "stopped"
    assert metadata["sample_count"] == 5
    assert len(metadata["events"]) == 2
    assert "system_charging_stats" not in json.loads(lines[0])


def test_charging_details_and_counter_reset_invalidate_estimate(tmp_path):
    session = ChargingSession("测试手机", base_dir=tmp_path)
    session.add_reading(make_reading(level=20, counter=5_000_000), details={"cycle_count": 12})
    # 电荷计数回退视为无效，不给出估算充入电量
    changes = session.add_reading(
        make_reading(level=30, status="放电中", plugged="未连接电源", counter=100_000)
    )
    event = changes["event_finished"]
    assert event["outcome"] == "unplugged"
    assert event["counter_segment_valid"] is False
    assert event["estimated_charge_ah"] is None
    assert session.samples[0]["system_charging_stats"] == {"cycle_count": 12}
    session.finish()


def test_unplugged_outcome_and_stopped_event_is_resumable(tmp_path):
    first = ChargingSession("测试手机", base_dir=tmp_path)
    first.add_reading(make_reading(level=40, counter=1_000_000))
    first.add_reading(make_reading(level=45, counter=1_200_000))
    changes = first.finish()
    stopped = changes["event_finished"]
    assert stopped["outcome"] == "stopped"
    assert stopped["end_level"] == 45
    assert first.resumable_event is not None
    assert first.resumable_event["start_level"] == 40
    assert first.resumable_event["event_id"] == 1

    metadata = json.loads(first.metadata_path.read_text(encoding="utf-8"))
    assert metadata["resumable_event"]["last_charge_time"] is not None

    found = find_resumable_session("测试手机", base_dir=tmp_path)
    assert found is not None
    assert found["resumable_event"]["event_id"] == 1
    assert found["last_sample"]["level"] == 45
    assert found["source_session"] == str(first.directory)

    second = ChargingSession("测试手机", base_dir=tmp_path, continue_from=found)
    assert second.resumed is True
    assert second.active_event is not None
    assert second.active_event["event_id"] == 1
    assert second.active_event["resumed"] is True
    assert second.active_event["resumed_gap_seconds"] is not None
    assert second.active_event["start_level"] == 40

    next_started = second.add_reading(make_reading(level=46, counter=1_300_000))
    assert "event_started" not in next_started
    assert second.active_event["end_level"] == 46
    assert second.active_event["sample_count"] == 3

    ended = second.add_reading(make_reading(level=50, status="放电中", plugged="未连接电源", counter=1_400_000))
    event = ended["event_finished"]
    assert event["outcome"] == "unplugged"
    assert event["start_level"] == 40
    assert event["end_level"] == 50
    assert event["added_percentage_points"] == 10
    assert event["resumed"] is True
    assert len(second.events) == 1
    second.finish()

    # 源会话已被接续（且事件已结算），不再作为可接续记录出现
    assert find_resumable_session("测试手机", base_dir=tmp_path) is None


def test_second_stop_while_charging_chains_resume_to_latest_session(tmp_path):
    first = ChargingSession("测试手机", base_dir=tmp_path)
    first.add_reading(make_reading(level=40, counter=1_000_000))
    first.finish()

    found = find_resumable_session("测试手机", base_dir=tmp_path)
    second = ChargingSession("测试手机", base_dir=tmp_path, continue_from=found)
    second.add_reading(make_reading(level=44, counter=1_100_000))
    second.finish()

    latest = find_resumable_session("测试手机", base_dir=tmp_path)
    assert latest is not None
    assert latest["source_session"] == str(second.directory)
    assert latest["resumable_event"]["start_level"] == 40
    assert latest["last_sample"]["level"] == 44
    supersedes = json.loads(second.metadata_path.read_text(encoding="utf-8"))["supersedes"]
    assert Path(first.directory).resolve().as_posix() in [Path(p).resolve().as_posix() for p in supersedes]


def test_find_resumable_requires_same_model_recent_session_and_charger(tmp_path):
    session = ChargingSession("测试手机", base_dir=tmp_path)
    session.add_reading(make_reading(level=30))
    session.finish()
    assert find_resumable_session("其他手机", base_dir=tmp_path) is None
    assert find_resumable_session("测试手机", base_dir=tmp_path) is not None

    metadata = json.loads(session.metadata_path.read_text(encoding="utf-8"))
    stale = (session.started_at - timedelta(hours=13)).isoformat()
    metadata["ended_at"] = stale
    session.metadata_path.write_text(json.dumps(metadata, ensure_ascii=False), encoding="utf-8")
    assert find_resumable_session("测试手机", base_dir=tmp_path) is None


def test_finish_with_unplugged_outcome_settles_event_without_resumable(tmp_path):
    session = ChargingSession("测试手机", base_dir=tmp_path)
    session.add_reading(make_reading(level=40, counter=1_000_000))
    session.add_reading(make_reading(level=48, counter=1_300_000))
    changes = session.finish("unplugged")
    event = changes["event_finished"]
    assert event["outcome"] == "unplugged"
    assert event["start_level"] == 40
    assert event["end_level"] == 48
    assert event["added_percentage_points"] == 8
    assert session.resumable_event is None
    assert session.status == "stopped"
    metadata = json.loads(session.metadata_path.read_text(encoding="utf-8"))
    assert metadata["resumable_event"] is None
    assert metadata["events"][0]["outcome"] == "unplugged"
    assert find_resumable_session("测试手机", base_dir=tmp_path) is None


def test_finish_when_not_in_charging_has_no_resumable_event(tmp_path):
    session = ChargingSession("测试手机", base_dir=tmp_path)
    session.add_reading(make_reading(level=50, status="放电中", plugged="未连接电源"))
    assert session.finish() == {}
    assert session.resumable_event is None
    with pytest.raises(RuntimeError):
        session.add_reading(make_reading())
