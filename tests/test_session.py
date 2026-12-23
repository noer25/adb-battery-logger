import json

from battery_logger.models import BatteryReading
from battery_logger.session import RecordingSession


def make_session(tmp_path):
    return RecordingSession(
        device_model="测试手机",
        tester="编辑",
        test_type="3小时游戏续航测试",
        stage_names=["阶段一", "阶段二"],
        template_name="3小时游戏续航模板.xlsx",
        base_dir=tmp_path,
    )


def test_session_records_and_finishes_stages(tmp_path):
    session = make_session(tmp_path)
    session.add_reading(BatteryReading(level=100, scale=100))
    session.add_reading(BatteryReading(level=95, scale=100))
    first = session.end_stage()
    assert first["consumed_percentage_points"] == 5
    assert first["start_sample_index"] == 0
    assert first["end_sample_index"] == 1

    session.start_stage()
    session.add_reading(BatteryReading(level=94, scale=100))
    session.add_reading(BatteryReading(level=90, scale=100))
    session.finish()
    assert session.status == "finished"
    assert len(session.stage_results) == 2
    assert session.stage_results[1]["completed"] is False
    assert session.stage_results[1]["consumed_percentage_points"] == 4

    lines = session.samples_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 4
    assert all(json.loads(line)["level"] is not None for line in lines)
    metadata = json.loads(session.metadata_path.read_text(encoding="utf-8"))
    assert metadata["sample_count"] == 4
    assert metadata["status"] == "finished"


def test_same_second_sessions_use_unique_directories(tmp_path):
    first = make_session(tmp_path)
    second = make_session(tmp_path)
    assert first.directory != second.directory
    assert second.directory.name.endswith("_1")
    first.finish()
    second.finish()


def test_safe_name_handles_windows_reserved_and_trailing_chars(tmp_path):
    session = RecordingSession(
        device_model="  CON  ",
        tester="编辑",
        test_type="3小时游戏续航测试",
        stage_names=["阶段一"],
        template_name="3小时游戏续航模板.xlsx",
        base_dir=tmp_path,
    )
    assert session.directory.name.endswith("_CON")
    session.finish()

    second = RecordingSession(
        device_model=" 品牌. ",
        tester="编辑",
        test_type="3小时游戏续航测试",
        stage_names=["阶段一"],
        template_name="3小时游戏续航模板.xlsx",
        base_dir=tmp_path,
    )
    assert second.directory.name.endswith("_品牌")
    second.finish()

    third = RecordingSession(
        device_model="<<<>>>",
        tester="编辑",
        test_type="3小时游戏续航测试",
        stage_names=["阶段一"],
        template_name="3小时游戏续航模板.xlsx",
        base_dir=tmp_path,
    )
    assert "_" in third.directory.name
    third.finish()


def test_end_stage_uses_stage_sample_indexes(tmp_path):
    session = make_session(tmp_path)
    session.add_reading(BatteryReading(level=100, scale=100))
    session.end_stage()
    assert session.stage_active is False
    assert session.add_reading(BatteryReading(level=90, scale=100)) is None
    session.start_stage()
    session.add_reading(BatteryReading(level=94, scale=100))
    session.add_reading(BatteryReading(level=85, scale=100))
    result = session.end_stage()
    assert result["start_sample_index"] == 1
    assert result["end_sample_index"] == 2
    assert result["consumed_percentage_points"] == 9
    session.finish()


def test_paused_stage_ignores_readings_and_requires_manual_start(tmp_path):
    session = make_session(tmp_path)
    session.add_reading(BatteryReading(level=100, scale=100))
    session.end_stage()
    assert session.add_reading(BatteryReading(level=95, scale=100)) is None
    assert len(session.samples) == 1
    assert session.stage_active is False
    try:
        session.end_stage()
    except RuntimeError as exc:
        assert "尚未开始" in str(exc)
    else:
        raise AssertionError("暂停阶段不应重复结算")
    session.start_stage()
    assert session.stage_active is True
    session.add_reading(BatteryReading(level=94, scale=100))
    assert len(session.samples) == 2
    session.finish()


def test_empty_stage_cannot_be_finalized(tmp_path):
    session = make_session(tmp_path)
    session.add_reading(BatteryReading(level=80, scale=100))
    session.end_stage()
    try:
        session.end_stage()
    except RuntimeError as exc:
        assert "尚未开始" in str(exc)
    else:
        raise AssertionError("暂停阶段不应结算")
    session.start_stage()
    try:
        session.end_stage()
    except RuntimeError as exc:
        assert "没有有效采样" in str(exc)
    else:
        raise AssertionError("空阶段不应结算")
    session.finish()


def test_settings_store_handles_non_dict_and_corrupt_json(tmp_path):
    from battery_logger.settings import DEFAULT_SETTINGS, SettingsStore

    path = tmp_path / "settings.json"
    store = SettingsStore(path)
    for content in ('["not", "dict"]', '"plain string"', "123", "{broken"):
        path.write_text(content, encoding="utf-8")
        assert store.load() == DEFAULT_SETTINGS

    path.write_text('{"sample_interval": 5, "tester": "甲"}', encoding="utf-8")
    loaded = store.load()
    assert loaded["sample_interval"] == 5
    assert loaded["tester"] == "甲"
    assert loaded["charge_auto_stop"] is True
