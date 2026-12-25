import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox

from battery_logger.settings import DEFAULT_SETTINGS, SettingsStore
from battery_logger.templates import TemplateManager
from battery_logger.template_settings_dialog import TemplateSettingsDialog
from battery_logger.ui_theme import (
    DEFAULT_THEME,
    THEMES,
    THEME_NAMES,
    app_stylesheet,
    apply_application_theme,
    current_theme,
    normalize_theme,
)

app = QApplication.instance() or QApplication([])


@pytest.fixture
def make_window(tmp_path, monkeypatch):
    from battery_logger.main_window import MainWindow

    windows = []
    monkeypatch.setattr("battery_logger.session.sessions_root", lambda: tmp_path / "sessions")
    monkeypatch.setattr("battery_logger.charging.charging_sessions_root", lambda: tmp_path / "charging_sessions")
    monkeypatch.setattr("battery_logger.main_window.SettingsStore", lambda: SettingsStore(tmp_path / "settings.json"))
    monkeypatch.setattr("battery_logger.main_window.TemplateManager", lambda: TemplateManager(tmp_path / "templates"))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.No)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: QMessageBox.Ok)
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **k: QMessageBox.Ok)

    def _make():
        window = MainWindow()
        windows.append(window)
        return window

    yield _make

    for window in reversed(windows):
        if not window._closing:
            window.close()
    for window in windows:
        window.deleteLater()
    apply_application_theme(app, "RED")
    app.processEvents()


def _pen_hex(curve) -> str:
    return curve.opts["pen"].color().name().upper()


def _accent_icon_label(widget):
    for label in widget.findChildren(QLabel):
        spec = getattr(label, "_icon_label_spec", None)
        if spec is not None and spec[1] == "@accent":
            return label
    raise AssertionError("未找到使用主题主色的图标标签")


def test_theme_palettes_and_stylesheets_cover_reference_colors():
    import re

    assert DEFAULT_THEME == "RED"
    assert THEME_NAMES == ("RED", "BLUE")
    assert normalize_theme(" blue ") == "BLUE"
    assert normalize_theme("unknown") == "RED"
    assert normalize_theme(None) == "RED"

    red = THEMES["RED"]
    blue = THEMES["BLUE"]
    assert (red.accent, red.app_bg) == ("#E4002B", "#F3F5F9")
    assert blue.accent == "#6366F1"
    assert blue.accent_alt == "#818CF8"
    assert blue.accent_soft == "#E0E7FF"
    assert blue.app_bg == "#F8FAFC"
    assert blue.ink == "#1E293B"

    red_qss = app_stylesheet("RED")
    blue_qss = app_stylesheet("BLUE")
    assert "#E4002B" in red_qss and "#6366F1" not in red_qss
    for color in ("#6366F1", "#E0E7FF", "#F8FAFC", "#1E293B"):
        assert color in blue_qss
    stop_rule = re.search(r"QPushButton#stopButton\s*\{([^}]*)\}", blue_qss).group(1)
    assert "#D00026" in stop_rule and "#6366F1" not in stop_rule
    error_rule = re.search(r'QLabel#statusBox\[tone="error"\]\s*\{([^}]*)\}', blue_qss).group(1)
    assert "#C20025" in error_rule and "#F4C4CD" in error_rule
    assert "$" not in red_qss and "$" not in blue_qss


def test_settings_store_normalizes_and_persists_theme(tmp_path):
    path = tmp_path / "settings.json"
    store = SettingsStore(path)
    assert DEFAULT_SETTINGS["theme"] == "RED"
    assert store.load()["theme"] == "RED"

    store.save({"theme": "blue", "pairing_code": "123456"})
    loaded = store.load()
    assert loaded["theme"] == "BLUE"
    assert "pairing_code" not in loaded
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["theme"] == "BLUE"

    path.write_text('{"theme": "PURPLE"}', encoding="utf-8")
    assert store.load()["theme"] == "RED"


def test_window_theme_switch_refreshes_everything_and_persists(make_window, tmp_path):
    window = make_window()
    assert window._theme == "RED"
    assert window.theme_combo.currentData() == "RED"
    assert window.theme_combo.itemText(0) == "RED"
    assert window.theme_combo.itemText(1) == "BLUE"
    assert "#E4002B" in window.styleSheet()

    window.refresh_plot()
    assert _pen_hex(window.curve) == "#E4002B"

    accent_label = _accent_icon_label(window)
    icon_before = accent_label.pixmap().toImage()
    window.charge_follow_checkbox.setChecked(True)
    toggle_before = window.charge_follow_checkbox.grab().toImage()

    dialog = TemplateSettingsDialog(["阶段一"], title="主题联动测试")
    dialog.show()
    dialog_accent_icon = _accent_icon_label(dialog)
    dialog_icon_before = dialog_accent_icon.pixmap().toImage()
    app.processEvents()

    window.theme_combo.setCurrentIndex(window.theme_combo.findData("BLUE"))
    app.processEvents()
    window.show()
    app.processEvents()

    assert window._theme == "BLUE"
    assert current_theme() == "BLUE"
    assert window.settings_store.load()["theme"] == "BLUE"
    assert app.palette().color(QPalette.ColorRole.Highlight).name().upper() == "#6366F1"
    assert _pen_hex(window.curve) == "#6366F1"
    assert _pen_hex(window.charge_speed_curve) == "#818CF8"
    assert "#6366F1" in window._plot_legend_widgets[window.plot_widget][1].styleSheet()
    assert window.plot_widget.getAxis("left").labelText == "电量 (%)"
    assert window.plot_widget.getAxis("bottom").labelText == "总经过时间 (s)"
    assert "#6366F1" in app.styleSheet()
    assert accent_label.pixmap().toImage() != icon_before
    assert window.charge_follow_checkbox.grab().toImage() != toggle_before
    assert dialog_accent_icon.pixmap().toImage() != dialog_icon_before

    window.device_card.set_state("error", "连接失败")
    assert "#C20025" in window.device_card.name_label.styleSheet()
    assert "#FDECEF" in window.device_card.icon_holder.styleSheet()

    window.sample_history = [
        {"elapsed_seconds": 0, "level": 90, "scale": 100, "voltage_mv": 4200, "temperature_c": 30},
        {"elapsed_seconds": 10, "level": 88, "scale": 100, "voltage_mv": 4180, "temperature_c": 31},
    ]
    window.refresh_plot()
    assert _pen_hex(window.curve) == "#6366F1"
    window.level_card.set_value("88", tone="accent")
    assert window.level_card.value_label.property("tone") == "accent"

    window.close()
    dialog.close()
    reopened = make_window()
    assert reopened._theme == "BLUE"
    assert reopened.theme_combo.currentData() == "BLUE"
    assert _pen_hex(reopened.curve) == "#6366F1"
    reopened.set_theme("RED")
    assert reopened.settings_store.load()["theme"] == "RED"
    assert _pen_hex(reopened.curve) == "#E4002B"


def test_external_global_theme_switch_updates_window_and_close_saves(make_window, tmp_path):
    window = make_window()
    apply_application_theme(app, "BLUE")
    app.processEvents()

    assert window._theme == "BLUE"
    assert window.theme_combo.currentData() == "BLUE"
    assert _pen_hex(window.curve) == "#6366F1"
    assert "#6366F1" in window._plot_legend_widgets[window.plot_widget][1].styleSheet()

    window.close()
    assert SettingsStore(tmp_path / "settings.json").load()["theme"] == "BLUE"


def test_invalid_saved_theme_falls_back_to_red_window(make_window, tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"theme": "green", "device_model": "保留型号"}), encoding="utf-8")
    apply_application_theme(app, "BLUE")

    window = make_window()
    assert window._theme == "RED"
    assert window.theme_combo.currentData() == "RED"
    assert window.model_input.text() == "保留型号"
    assert _pen_hex(window.curve) == "#E4002B"
