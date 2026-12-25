import json
import os
import sys
from pathlib import Path

import pytest
from openpyxl import Workbook, load_workbook

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMessageBox

from battery_logger.exporter import export_session
from battery_logger.main_window import MainWindow
from battery_logger.template_settings_dialog import TemplateSettingsDialog
from battery_logger.models import BatteryReading
from battery_logger.session import RecordingSession
from battery_logger.settings import SettingsStore
from battery_logger.templates import TemplateManager


app = QApplication.instance() or QApplication([])


def make_window(tmp_path, monkeypatch):
    monkeypatch.setattr("battery_logger.session.sessions_root", lambda: tmp_path / "sessions")
    monkeypatch.setattr("battery_logger.main_window.SettingsStore", lambda: SettingsStore(tmp_path / "settings.json"))
    window = MainWindow()
    window.adb_path = str(tmp_path / "adb.exe")
    window.serial = "127.0.0.1:5555"
    window.model_input.setText("测试手机")
    window._reload_templates()
    window.test_type_combo.setCurrentIndex(0)
    window.start_button.setEnabled(True)
    window.worker = None
    return window


def test_stage_end_requires_manual_next_stage_and_logs_it(tmp_path, monkeypatch):
    window = make_window(tmp_path, monkeypatch)
    window.start_test()
    window.worker.stop()
    window.worker.wait(1000)
    assert window.end_stage_button.isEnabled()
    assert not window.begin_stage_button.isEnabled()

    window.on_reading(BatteryReading(level=100, scale=100, voltage_mv=4300, temperature_c=30))
    window.on_reading(BatteryReading(level=95, scale=100, voltage_mv=4200, temperature_c=31))
    window.end_current_stage()
    assert window.session.stage_active is False
    assert window.begin_stage_button.isEnabled()
    assert not window.end_stage_button.isEnabled()
    assert window.stage_table.item(1, 5).text() == "待开始"

    before = len(window.sample_history)
    window.on_reading(BatteryReading(level=90, scale=100))
    assert len(window.sample_history) == before

    log_text = window.log_output.toPlainText()
    assert "阶段结束" in log_text
    assert "测试已暂停" in log_text

    window.start_next_stage()
    assert window.session.stage_active is True
    assert window.stage_table.item(1, 5).text() == "进行中"
    assert "开始下一阶段" in window.log_output.toPlainText()
    window.session.finish()
    window.close()


def test_plot_y_range_follows_data(tmp_path, monkeypatch):
    window = make_window(tmp_path, monkeypatch)
    window.sample_history = [
        {"elapsed_seconds": 0, "level": 95, "scale": 100, "voltage_mv": 4300, "temperature_c": 30},
        {"elapsed_seconds": 10, "level": 80, "scale": 100, "voltage_mv": 4100, "temperature_c": 40},
    ]
    window.metric_combo.setCurrentIndex(0)
    window.refresh_plot()
    low, high = window.plot_widget.viewRange()[1]
    assert low >= 0 and high <= 100
    assert low < 80 and high > 95

    window.metric_combo.setCurrentIndex(1)
    window.refresh_plot()
    low, high = window.plot_widget.viewRange()[1]
    assert low < 4.1 and high > 4.3

    window.metric_combo.setCurrentIndex(2)
    window.refresh_plot()
    low, high = window.plot_widget.viewRange()[1]
    assert low < 30 and high > 40
    window.close()


def test_template_menu_actions_and_duration_alert(tmp_path, monkeypatch):
    monkeypatch.setattr("battery_logger.main_window.TemplateManager", lambda: TemplateManager(tmp_path / "templates"))
    window = make_window(tmp_path, monkeypatch)
    window.template_settings_button.click()
    assert window.template_settings_button.menu() is window.template_menu
    assert window.template_settings_button.text() == "模板设置菜单"
    assert window.template_menu.title() == ""
    action_texts = [
        action.text() for action in window.template_menu.actions() if not action.isSeparator()
    ]
    assert action_texts == [
        "下载当前模板", "编辑当前模板", "删除当前模板", "导入新模板", "恢复内置模板",
    ]
    assert sum(action.isSeparator() for action in window.template_menu.actions()) == 1
    assert window.delete_template_action.isEnabled()
    assert not window.restore_builtin_action.isEnabled()
    assert not hasattr(window, "download_template_button")
    assert not hasattr(window, "import_template_button")
    assert window.template_settings_button.toolTip()

    template = window._selected_template()
    window.template_manager.update_template(
        template.template_id,
        display_name="短流程测试模板",
        stage_durations_minutes=[2, 2, 3, 4, 5, 6],
        export_options={"raw_samples": False, "top_summary": False},
    )
    window._reload_templates(template.template_id)
    assert window.test_type_combo.currentText() == "短流程测试模板"
    window.start_test()
    window.worker.stop()
    window.worker.wait(1000)
    window.session._stage_started_monotonic -= 121
    window._reminded_stage = None
    alerts = []
    window._show_alert = lambda title, message: alerts.append((title, message))
    window._tick()
    assert "2 分钟" in window.stage_status.text()
    assert alerts and "2 分钟" in alerts[0][1]
    assert window.session.stage_durations_minutes == (2, 2, 3, 4, 5, 6)
    assert window.session.export_options["raw_samples"] is False
    assert not window.template_settings_button.isEnabled()
    assert not window.delete_template_action.isEnabled()
    window.session.finish()
    window.close()


def make_custom_xlsx(path, sheet_name="菜单自定义", stages=("阶段甲", "阶段乙")):
    wb = Workbook()
    ws = wb.active
    ws.title = sheet_name
    ws["B11"], ws["C11"], ws["D11"] = "项目", "消耗电量", "剩余电量"
    for row, stage in enumerate(stages, 12):
        ws.cell(row=row, column=2, value=stage)
    wb.save(path)
    wb.close()
    return path


def test_delete_custom_template_from_menu_updates_selection_and_settings(tmp_path, monkeypatch):
    monkeypatch.setattr("battery_logger.main_window.TemplateManager", lambda: TemplateManager(tmp_path / "templates"))
    window = make_window(tmp_path, monkeypatch)
    source = make_custom_xlsx(tmp_path / "原始自定义.xlsx")
    custom = window.template_manager.import_template(source, display_name="待删除自定义")
    window._reload_templates(custom.template_id)
    deleted_index = window.test_type_combo.currentIndex()
    assert custom.template_id in [
        window.test_type_combo.itemData(i) for i in range(window.test_type_combo.count())
    ]

    questions = []
    monkeypatch.setattr(
        "battery_logger.main_window.QMessageBox.question",
        lambda *args: questions.append(args) or QMessageBox.No,
    )
    window.delete_current_template()
    assert len(questions) == 1
    assert custom.path.is_file()

    monkeypatch.setattr("battery_logger.main_window.QMessageBox.question", lambda *args: QMessageBox.Yes)
    window.delete_current_template()
    assert not custom.path.exists()
    assert source.is_file()
    assert window.test_type_combo.findData(custom.template_id) == -1
    assert window.test_type_combo.count() == 3
    assert window.test_type_combo.currentIndex() == min(deleted_index, 2)
    saved = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
    assert saved["template_id"] == window.test_type_combo.currentData()
    assert not window.restore_builtin_action.isEnabled()
    assert window.delete_template_action.isEnabled()
    assert "已删除模板“待删除自定义”" in window.log_output.toPlainText()
    window.close()


def test_delete_builtin_template_and_restore_from_menu(tmp_path, monkeypatch):
    monkeypatch.setattr("battery_logger.main_window.TemplateManager", lambda: TemplateManager(tmp_path / "templates"))
    window = make_window(tmp_path, monkeypatch)
    builtin = window._selected_template()
    asset_path = builtin.path
    window.template_manager.update_template(
        builtin.template_id, "自定义内置名", [10, 20, 30, 40, 50, 60], builtin.export_options
    )
    window._reload_templates(builtin.template_id)
    monkeypatch.setattr("battery_logger.main_window.QMessageBox.question", lambda *args: QMessageBox.Yes)

    window.delete_current_template()
    assert asset_path.is_file()
    assert window.test_type_combo.findData(builtin.template_id) == -1
    assert window.test_type_combo.count() == 2
    assert window.restore_builtin_action.isEnabled()
    assert window.delete_template_action.isEnabled()

    window.test_type_combo.setCurrentIndex(window.test_type_combo.count() - 1)
    selected_before_restore = window.test_type_combo.currentData()
    window.restore_builtin_templates()
    assert window.test_type_combo.count() == 3
    assert window.test_type_combo.currentData() == selected_before_restore
    assert window.template_manager.get(builtin.template_id).display_name == "自定义内置名"
    assert not window.restore_builtin_action.isEnabled()
    window.close()


def test_template_menu_disables_current_actions_when_list_empty(tmp_path, monkeypatch):
    monkeypatch.setattr("battery_logger.main_window.TemplateManager", lambda: TemplateManager(tmp_path / "templates"))
    window = make_window(tmp_path, monkeypatch)
    for template in window.template_manager.list_templates():
        window.template_manager.delete_template(template.template_id)
    window._reload_templates()

    assert window.test_type_combo.count() == 0
    assert not window.download_template_action.isEnabled()
    assert not window.edit_template_action.isEnabled()
    assert not window.delete_template_action.isEnabled()
    assert window.import_template_action.isEnabled()
    assert window.restore_builtin_action.isEnabled()
    assert window.template_settings_button.toolTip()

    warnings = []
    monkeypatch.setattr(
        "battery_logger.main_window.QMessageBox.warning",
        lambda *args: warnings.append(args),
    )
    window.start_test()
    assert warnings and warnings[0][1] == "模板不可用"
    window.restore_builtin_templates()
    assert window.test_type_combo.count() == 3
    assert window.delete_template_action.isEnabled()
    window.close()


def test_delete_template_guards_busy_states_and_preserves_finished_session_export(tmp_path, monkeypatch):
    monkeypatch.setattr("battery_logger.main_window.TemplateManager", lambda: TemplateManager(tmp_path / "templates"))
    monkeypatch.setattr("battery_logger.session.sessions_root", lambda: tmp_path / "sessions")
    window = make_window(tmp_path, monkeypatch)
    source = make_custom_xlsx(tmp_path / "会话模板.xlsx", "会话自定义表")
    custom = window.template_manager.import_template(source, display_name="会话自定义")
    window._reload_templates(custom.template_id)

    session = RecordingSession(
        device_model="删除验证机",
        tester="",
        test_type=custom.test_type,
        stage_names=list(custom.stage_names),
        template_name=custom.template_name,
        template_path=custom.path,
        template_display_name=custom.display_name,
        base_dir=tmp_path / "sessions",
    )
    session.add_reading(BatteryReading(level=100, scale=100))
    session.add_reading(BatteryReading(level=95, scale=100))
    session.finish()
    window.session = session

    questions = []
    informations = []
    monkeypatch.setattr(
        "battery_logger.main_window.QMessageBox.question",
        lambda *args: questions.append(args) or QMessageBox.Yes,
    )
    monkeypatch.setattr(
        "battery_logger.main_window.QMessageBox.information",
        lambda *args: informations.append(args),
    )

    window.exporting = True
    window.delete_current_template()
    assert informations and informations[-1][1] == "正在导出"
    assert not questions
    assert custom.path.is_file()
    window.exporting = False

    window.delete_current_template()
    assert len(questions) == 1
    assert not custom.path.exists()
    snapshot = Path(session.template_path)
    assert snapshot == session.directory / "template_snapshot.xlsx"
    assert snapshot.is_file()
    metadata = json.loads(session.metadata_path.read_text(encoding="utf-8"))
    assert metadata["template_path"] == str(snapshot.resolve())

    output = tmp_path / "导出不受删除影响.xlsx"
    export_session(session, output, snapshot)
    wb = load_workbook(output)
    assert custom.test_type in wb.sheetnames
    assert "测试信息" in wb.sheetnames
    wb.close()

    other_source = make_custom_xlsx(tmp_path / "进行中模板.xlsx", "进行中自定义表")
    other = window.template_manager.import_template(other_source, display_name="进行中模板")
    window._reload_templates(other.template_id)
    active_session = RecordingSession(
        device_model="进行中手机",
        tester="",
        test_type=other.test_type,
        stage_names=list(other.stage_names),
        template_name=other.template_name,
        template_path=other.path,
        base_dir=tmp_path / "sessions",
    )
    window.session = active_session
    try:
        window.delete_current_template()
        assert informations[-1][1] == "测试进行中"
        assert len(questions) == 1
        assert other.path.is_file()
    finally:
        active_session.finish()
    window.close()


def test_template_settings_dialog_defaults_and_submit(tmp_path, monkeypatch):
    window = make_window(tmp_path, monkeypatch)
    dialog = TemplateSettingsDialog(["阶段甲", "阶段乙"], title="导入新模板", source_name="测试文件", parent=window)
    assert dialog.name_input.text() == "测试文件"
    assert [widget.text() for widget in dialog.duration_inputs] == ["60", "60"]
    assert all(checkbox.isChecked() for checkbox in dialog.export_checks.values())
    dialog.name_input.setText("自定义名称")
    dialog.duration_inputs[0].setText("35")
    dialog.export_checks["battery_curve"].setChecked(False)
    dialog.submit()
    assert dialog.result_data["display_name"] == "自定义名称"
    assert dialog.result_data["stage_durations_minutes"] == (35, 60)
    assert dialog.result_data["export_options"]["battery_curve"] is False
    assert dialog.result_data["export_options"]["test_info"] is True
    dialog.close()
    window.close()


def test_template_settings_dialog_rejects_invalid_values_without_blocking(tmp_path, monkeypatch):
    warnings = []
    monkeypatch.setattr("battery_logger.template_settings_dialog.QMessageBox.warning", lambda *args: warnings.append(args))
    dialog = TemplateSettingsDialog(["阶段甲", "阶段乙"], title="导入新模板", source_name="测试文件")
    dialog.name_input.setText("")
    assert dialog.result_data is None
    dialog.submit()
    assert warnings and dialog.result_data is None

    dialog.name_input.setText("合法名称")
    dialog.duration_inputs[0].setText("1.5")
    dialog.submit()
    assert len(warnings) == 2
    assert dialog.result_data is None

    dialog.duration_inputs[0].setText("0")
    dialog.submit()
    assert len(warnings) == 3
    assert dialog.result_data is None

    dialog.duration_inputs[0].setText("45")
    dialog.duration_inputs[1].setText("90")
    dialog.submit()
    assert dialog.result_data["stage_durations_minutes"] == (45, 90)
    dialog.close()


class _StubSignal:
    def connect(self, slot):
        pass


class StubWorker:
    """替代 BatteryWorker：不启动真实线程，只记录构造参数。"""

    def __init__(self, *args, **kwargs):
        self.args = args
        self.kwargs = kwargs
        self.stopped = False
        self.reading_ready = _StubSignal()
        self.error_occurred = _StubSignal()
        self.recovered = _StubSignal()
        self.checkpoint_due = _StubSignal()

    def start(self):
        pass

    def stop(self):
        self.stopped = True

    def wait(self, timeout=None):
        return True


def test_mode_tabs_switch_between_discharge_and_charging_pages(tmp_path, monkeypatch):
    window = make_window(tmp_path, monkeypatch)
    assert window.mode_tabs.count() == 2
    assert window.mode_tabs.tabText(0) == "耗电记录"
    assert window.mode_tabs.tabText(1) == "充电记录"
    assert window.mode_stack.count() == 2
    window.mode_tabs.setCurrentIndex(0)
    assert window.mode_stack.currentIndex() == 0
    assert window.active_mode == "discharge"

    window.mode_tabs.setCurrentIndex(1)
    assert window.mode_stack.currentIndex() == 1
    assert window.active_mode == "charging"

    window.mode_tabs.setCurrentIndex(0)
    assert window.mode_stack.currentIndex() == 0
    window.close()


def test_charging_session_records_and_updates_ui(tmp_path, monkeypatch):
    monkeypatch.setattr("battery_logger.charging.charging_sessions_root", lambda: tmp_path / "charging_sessions")
    monkeypatch.setattr("battery_logger.main_window.BatteryWorker", StubWorker)
    window = make_window(tmp_path, monkeypatch)
    window.adb_path = str(tmp_path / "adb.exe")
    window.serial = "127.0.0.1:5555"
    window.model_input.setText("测试手机")
    window.charge_follow_checkbox.setChecked(False)
    window.mode_tabs.setCurrentIndex(1)

    window.start_charging()
    assert window.charge_session is not None
    assert window.charge_session.active is True
    assert not window.charge_start_button.isEnabled()
    assert not window.start_button.isEnabled()
    assert window.charge_stop_button.isEnabled()
    assert window.charge_interval_combo.isEnabled() is False

    window.on_charge_reading((
        BatteryReading(level=40, scale=100, voltage_mv=4000, temperature_c=30.0, status="充电中", plugged="USB", charge_counter_uah=1_000_000),
        {"cycle_count": 7},
    ))
    window.on_charge_reading((
        BatteryReading(level=55, scale=100, voltage_mv=4200, temperature_c=33.0, status="充电中", plugged="USB", charge_counter_uah=1_500_000),
        {},
    ))
    assert window.charge_level_value.text() == "55"
    assert window.charge_level_card.unit_label.text() == "%"
    assert window.charge_voltage_value.text() == "4.200"
    assert window.charge_voltage_card.unit_label.text() == "V"
    assert window.charge_metric_combo.itemText(0) == "电量 (%)"
    assert window.charge_metric_combo.itemText(1) == "电压 (V)"
    assert window.charge_temperature_value.text() == "33.0"
    assert window.charge_temperature_card.unit_label.text() == "°C"
    assert window.charge_mode_value.text() == "有线充电"
    assert window.charge_table.rowCount() == 1
    assert window.charge_table.item(0, 1).text() == "有线充电"
    assert "开始充电" in window.charge_log_output.toPlainText()
    from battery_logger.speed_curve import event_curve_for_session, format_curve_level

    expected = event_curve_for_session(window.charge_session)
    speed_x, speed_y = window.charge_speed_curve.getData()
    assert [float(v) for v in speed_x] == [float(n["minutes"]) for n in expected]
    assert [float(v) for v in speed_y] == [float(n["level"]) for n in expected]
    assert [label.toPlainText() for label in window.charge_speed_labels] == [
        format_curve_level(n["level"]) for n in expected
    ]

    window.on_charge_reading((
        BatteryReading(level=60, scale=100, voltage_mv=4150, temperature_c=34.0, status="充电中", plugged="无线充电", charge_counter_uah=1_600_000),
        {},
    ))
    assert window.charge_table.rowCount() == 2
    assert window.charge_table.item(0, 5).text() == "方式改变"
    assert window.charge_table.item(1, 1).text() == "无线充电"
    assert window.charge_table.item(1, 5).text() == "进行中"

    window.on_charge_reading((
        BatteryReading(level=100, scale=100, voltage_mv=4350, temperature_c=35.0, status="已充满", plugged="无线充电", charge_counter_uah=2_000_000),
        {},
    ))
    assert window.charge_table.item(1, 3).text() == "100%"
    assert window.charge_table.item(1, 4).text() == "+40 个百分点"
    assert window.charge_table.item(1, 5).text() == "已充满"
    assert "已充满" in window.charge_log_output.toPlainText()
    # 曲线取最后一个充电事件（无线段 60% → 100%），节点标签为百分比，且与导出数据同源。
    expected = event_curve_for_session(window.charge_session)
    assert [(n["level"]) for n in expected] == [60.0, 100.0]
    speed_x, speed_y = window.charge_speed_curve.getData()
    assert [float(v) for v in speed_y] == [60.0, 100.0]
    assert [label.toPlainText() for label in window.charge_speed_labels] == ["60%", "100%"]

    window._finish_charging()
    assert window.charge_session.active is False
    assert window.charge_worker.stopped is True
    assert window.charge_start_button.isEnabled()
    assert window.charge_stop_button.isEnabled() is False
    assert window.charge_export_button.isEnabled() is True
    assert window.charge_interval_combo.isEnabled() is True
    assert window.start_button.isEnabled() is True
    assert (tmp_path / "charging_sessions").is_dir()
    window.close()


def test_charging_auto_stops_on_disconnect_and_saves_for_export(tmp_path, monkeypatch):
    monkeypatch.setattr("battery_logger.charging.charging_sessions_root", lambda: tmp_path / "charging_sessions")
    monkeypatch.setattr("battery_logger.main_window.BatteryWorker", StubWorker)
    window = make_window(tmp_path, monkeypatch)
    window.adb_path = str(tmp_path / "adb.exe")
    window.serial = "127.0.0.1:5555"
    window.model_input.setText("测试手机")
    window.charge_follow_checkbox.setChecked(False)
    window.mode_tabs.setCurrentIndex(1)

    window.start_charging()
    assert window.charge_session.active is True
    assert window.charge_auto_stop_checkbox.isEnabled() is False
    window.on_charge_reading((
        BatteryReading(level=40, scale=100, voltage_mv=4000, temperature_c=30.0, status="充电中", plugged="USB", charge_counter_uah=1_000_000),
        {},
    ))
    window.on_charge_reading((
        BatteryReading(level=55, scale=100, voltage_mv=4200, temperature_c=33.0, status="充电中", plugged="USB", charge_counter_uah=1_500_000),
        {},
    ))
    assert window.charge_session.active is True

    # 拔出数据线：该采样仍先写入，随后自动停止记录并保存。
    window.on_charge_reading((
        BatteryReading(level=56, scale=100, voltage_mv=3900, temperature_c=32.0, status="放电中", plugged="未连接电源", charge_counter_uah=1_510_000),
        {},
    ))
    assert window.charge_session.active is False
    assert window.charge_worker.stopped is True
    assert len(window.charge_session.samples) == 3
    events = window.charge_session.events
    assert len(events) == 1
    assert events[0]["outcome"] == "unplugged"
    assert events[0]["end_level"] == 56
    assert events[0]["added_percentage_points"] == 16
    assert window.charge_session.resumable_event is None
    assert window.charge_status.text().startswith("检测到充电断开，已自动停止充电记录")
    assert "已自动停止" in window.charge_log_output.toPlainText()
    assert window.charge_start_button.isEnabled() is True
    assert window.charge_stop_button.isEnabled() is False
    assert window.charge_export_button.isEnabled() is True
    assert window.charge_auto_stop_checkbox.isEnabled() is True
    assert window.start_button.isEnabled() is True
    assert window.charge_table.item(0, 5).text() == "断开电源"

    from battery_logger.exporter import export_charging_session

    output = tmp_path / "auto_stopped.xlsx"
    export_charging_session(window.charge_session, output)
    assert output.exists()
    window.close()


def test_charging_stays_recording_on_disconnect_when_auto_stop_disabled(tmp_path, monkeypatch):
    monkeypatch.setattr("battery_logger.charging.charging_sessions_root", lambda: tmp_path / "charging_sessions")
    monkeypatch.setattr("battery_logger.main_window.BatteryWorker", StubWorker)
    window = make_window(tmp_path, monkeypatch)
    window.adb_path = str(tmp_path / "adb.exe")
    window.serial = "127.0.0.1:5555"
    window.model_input.setText("测试手机")
    window.charge_follow_checkbox.setChecked(False)
    window.charge_auto_stop_checkbox.setChecked(False)
    window.mode_tabs.setCurrentIndex(1)

    window.start_charging()
    window.on_charge_reading((
        BatteryReading(level=40, scale=100, voltage_mv=4000, temperature_c=30.0, status="充电中", plugged="USB", charge_counter_uah=1_000_000),
        {},
    ))
    window.on_charge_reading((
        BatteryReading(level=41, scale=100, voltage_mv=3900, temperature_c=32.0, status="放电中", plugged="未连接电源", charge_counter_uah=1_010_000),
        {},
    ))
    assert window.charge_session.active is True
    assert window.charge_worker.stopped is False
    assert window.charge_table.item(0, 5).text() == "断开电源"
    assert "未在充电，持续监测中" in window.charge_status.text()
    window._finish_charging()
    window.close()


def test_charging_stays_recording_when_charger_stops_supplying_power(tmp_path, monkeypatch):
    monkeypatch.setattr("battery_logger.charging.charging_sessions_root", lambda: tmp_path / "charging_sessions")
    monkeypatch.setattr("battery_logger.main_window.BatteryWorker", StubWorker)
    window = make_window(tmp_path, monkeypatch)
    window.adb_path = str(tmp_path / "adb.exe")
    window.serial = "127.0.0.1:5555"
    window.model_input.setText("测试手机")
    window.charge_follow_checkbox.setChecked(False)
    window.mode_tabs.setCurrentIndex(1)

    window.start_charging()
    window.on_charge_reading((
        BatteryReading(level=40, scale=100, voltage_mv=4000, temperature_c=30.0, status="充电中", plugged="USB", charge_counter_uah=1_000_000),
        {},
    ))
    window.on_charge_reading((
        BatteryReading(level=41, scale=100, voltage_mv=3900, temperature_c=32.0, status="未充电", plugged="USB", charge_counter_uah=1_010_000),
        {},
    ))
    assert window.charge_session.active is True
    assert window.charge_table.item(0, 5).text() == "停止充电"
    window._finish_charging()
    window.close()


def test_charging_resume_reuses_unfinished_event_and_prevents_conflict(tmp_path, monkeypatch):
    from battery_logger.charging import ChargingSession

    monkeypatch.setattr("battery_logger.charging.charging_sessions_root", lambda: tmp_path / "charging_sessions")
    monkeypatch.setattr("battery_logger.main_window.BatteryWorker", StubWorker)
    seen_models = []
    monkeypatch.setattr(
        "battery_logger.main_window.QMessageBox.information",
        lambda *args: seen_models.append(args[1:3]),
    )
    window = make_window(tmp_path, monkeypatch)
    window.adb_path = str(tmp_path / "adb.exe")
    window.serial = "127.0.0.1:5555"
    window.model_input.setText("测试手机")
    window.mode_tabs.setCurrentIndex(1)

    previous = ChargingSession("测试手机", base_dir=tmp_path / "charging_sessions")
    previous.add_reading(
        BatteryReading(level=30, scale=100, voltage_mv=4000, temperature_c=30.0, status="充电中", plugged="USB", charge_counter_uah=500_000)
    )
    previous.finish()

    window.charge_follow_checkbox.setChecked(True)
    window.start_charging()
    assert window.charge_session is not None
    assert window.charge_session.resumed is True
    assert window.charge_table.rowCount() == 1
    assert window.charge_table.item(0, 2).text() == "30%"
    assert "接续" in window.charge_log_output.toPlainText()

    window.on_charge_reading((
        BatteryReading(level=35, scale=100, voltage_mv=4100, temperature_c=31.0, status="充电中", plugged="USB", charge_counter_uah=600_000),
        {},
    ))
    assert window.charge_table.rowCount() == 1
    assert window.charge_table.item(0, 2).text() == "30%"

    # 耗电测试与充电记录互斥
    window.start_test()
    assert window.session is None
    assert seen_models and "充电记录" in seen_models[-1][1]
    window._finish_charging()
    window.close()


def test_auto_stop_requires_prior_connection_and_ignores_unknown_power(tmp_path, monkeypatch):
    monkeypatch.setattr("battery_logger.charging.charging_sessions_root", lambda: tmp_path / "charging_sessions")
    monkeypatch.setattr("battery_logger.main_window.BatteryWorker", StubWorker)
    window = make_window(tmp_path, monkeypatch)
    window.charge_follow_checkbox.setChecked(False)
    window.charge_auto_stop_checkbox.setChecked(True)
    window.mode_tabs.setCurrentIndex(1)
    window.start_charging()

    # 未插线就开始记录：前两条未连接电源采样不触发自动停止
    window.on_charge_reading(BatteryReading(level=40, status="放电中", plugged="未连接电源", plugged_mask=0))
    window.on_charge_reading(BatteryReading(level=40, status="放电中", plugged="未连接电源", plugged_mask=0))
    assert window.charge_session.active is True

    # 插入 USB 后再插入状态未知/未知掩码位：不得误判为拔线
    window.on_charge_reading(BatteryReading(level=41, status="充电中", plugged="USB", plugged_mask=2))
    window.on_charge_reading(BatteryReading(level=41, status="充电中", plugged="其他（16）", plugged_mask=16))
    assert window.charge_session.active is True
    window.on_charge_reading(BatteryReading(level=41, status="充电中", plugged="未知", plugged_mask=None))
    assert window.charge_session.active is True

    # 明确物理断开（plugged_mask == 0）才自动停止
    window.on_charge_reading(BatteryReading(level=41, status="放电中", plugged="未连接电源", plugged_mask=0))
    assert window.charge_session.active is False
    window.close()


def test_discharge_stat_cards_do_not_duplicate_units(tmp_path, monkeypatch):
    window = make_window(tmp_path, monkeypatch)
    window.start_test()
    window.worker.stop()
    window.worker.wait(1000)
    window.on_reading(BatteryReading(level=85, scale=100, voltage_mv=4312, temperature_c=32.5, status="放电中"))
    assert window.level_value.text() == "85"
    assert window.level_card.unit_label.text() == "%"
    assert window.voltage_value.text() == "4.312"
    assert window.voltage_card.unit_label.text() == "V"
    assert window.temperature_value.text() == "32.5"
    assert window.temperature_card.unit_label.text() == "°C"
    window._finish_session()
    window.close()
