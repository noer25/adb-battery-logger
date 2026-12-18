import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from battery_logger.main_window import MainWindow
from battery_logger.template_settings_dialog import TemplateSettingsDialog
from battery_logger.models import BatteryReading
from battery_logger.session import RecordingSession
from battery_logger.templates import TemplateManager


app = QApplication.instance() or QApplication([])


def make_window(tmp_path, monkeypatch):
    monkeypatch.setattr("battery_logger.session.sessions_root", lambda: tmp_path / "sessions")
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
    action_texts = [action.text() for action in window.template_menu.actions()]
    assert action_texts == ["下载当前模板", "编辑当前模板", "导入新模板"]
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
    window.session.finish()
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
