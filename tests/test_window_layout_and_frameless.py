import ctypes
import os
import sys
from ctypes import wintypes
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox

from battery_logger import win_frameless as wf
from battery_logger.models import BatteryReading
from battery_logger.settings import SettingsStore
from battery_logger.templates import TemplateManager

app = QApplication.instance() or QApplication([])


class _Sig:
    def connect(self, *_args):
        pass


class StubWorker:
    def __init__(self, *args, **kwargs):
        self.reading_ready = _Sig()
        self.error_occurred = _Sig()
        self.recovered = _Sig()
        self.checkpoint_due = _Sig()
        self.stopped = False
        self.paused = False

    def start(self):
        pass

    def stop(self):
        self.stopped = True

    def wait(self, timeout=None):
        return True

    def set_paused(self, paused):
        self.paused = paused


@pytest.fixture
def make_window(tmp_path, monkeypatch):
    def _make():
        from battery_logger.main_window import MainWindow

        monkeypatch.setattr("battery_logger.session.sessions_root", lambda: tmp_path / "sessions")
        monkeypatch.setattr("battery_logger.charging.charging_sessions_root", lambda: tmp_path / "charging_sessions")
        monkeypatch.setattr("battery_logger.main_window.SettingsStore", lambda: SettingsStore(tmp_path / "settings.json"))
        monkeypatch.setattr("battery_logger.main_window.TemplateManager", lambda: TemplateManager(tmp_path / "templates"))
        monkeypatch.setattr("battery_logger.main_window.BatteryWorker", StubWorker)
        monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
        monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: QMessageBox.Ok)
        monkeypatch.setattr(QMessageBox, "critical", lambda *a, **k: QMessageBox.Ok)
        window = MainWindow()
        window.adb_path = str(tmp_path / "adb.exe")
        window.serial = "127.0.0.1:5555"
        window.model_input.setText("测试手机")
        return window

    return _make


def test_sidebar_long_unbroken_path_cannot_expand_content_width(make_window):
    window = make_window()
    try:
        for label in (window.backup_status, window.charge_backup_status):
            label.setText("自动备份：C:\\" + "A" * 500)
        for sidebar_content in (window.charge_follow_checkbox.parentWidget(), window.backup_status.parentWidget()):
            layout = sidebar_content.layout()
            layout.activate()
            assert layout.minimumSize().width() <= 296, layout.minimumSize().width()
        assert window.charge_follow_checkbox.maximumWidth() == 264
    finally:
        window.close()


def test_header_button_radius_and_status_fields_for_both_modes(make_window):
    from battery_logger.ui_theme import app_stylesheet
    import re

    qss = app_stylesheet()
    match = re.search(r"QPushButton#startButton\s*\{([^}]*)\}", qss)
    assert match and "border-radius: 8px" in match.group(1)
    assert "border-radius: 18px" not in qss

    window = make_window()
    try:
        window.show()
        window.mode_tabs.setCurrentIndex(1)
        window.charge_follow_checkbox.setChecked(False)
        window.start_charging()
        window.on_charge_reading(BatteryReading(level=55, scale=100, voltage_mv=4200, status="充电中", plugged="USB", plugged_mask=2))

        ch = window._page_headers["charging"]
        assert ch["status"].caption.text() == "记录状态"
        assert ch["status"].value.text() == "记录中"
        assert ch["infos"]["已记录采样"].caption.text() == "已记录采样"
        assert ch["infos"]["已记录采样"].value.text() == "1 条"
        assert ch["infos"]["充电事件"].caption.text() == "充电事件"
        assert ch["infos"]["充电事件"].value.text() == "1 次"
        assert ch["timer"].caption.geometry().bottom() < ch["timer"].value.geometry().top()
        window._finish_charging()
        assert ch["status"].value.text() == "待机"

        window.mode_tabs.setCurrentIndex(0)
        window.start_test()
        d = window._page_headers["discharge"]
        assert d["status"].caption.text() == "运行状态"
        assert d["status"].value.text() == "采集中"
        assert d["timer"].caption.geometry().bottom() < d["timer"].value.geometry().top()
        window.on_reading(BatteryReading(level=90, scale=100, status="放电中"))
        monkeypatch_show_alert = lambda *a: None
        window._show_alert = monkeypatch_show_alert
        window._flash_taskbar = lambda *a: None
        window.end_current_stage()
        assert d["status"].value.text() == "阶段暂停"
        window.start_next_stage()
        assert d["status"].value.text() == "采集中"
        window._finish_session()
        assert d["status"].value.text() == "待机"
    finally:
        window.close()


def test_frameless_top_bar_buttons_and_caption_hit_zones(make_window, monkeypatch):
    window = make_window()
    try:
        window.show()
        assert window.windowFlags() & Qt.FramelessWindowHint
        assert window.top_bar_frame.height() == 48
        assert window._win_min_btn.isVisible() and window._win_max_btn.isVisible() and window._win_close_btn.isVisible()

        # 本地坐标命中测试（逻辑坐标）
        bar = window.top_bar_frame
        tabs_center = window.mode_tabs.mapTo(window, window.mode_tabs.rect().center())
        assert wf.hit_test_local(window, bar, tabs_center.x(), tabs_center.y()) == wf.HTCLIENT
        close_center = window._win_close_btn.mapTo(window, window._win_close_btn.rect().center())
        assert wf.hit_test_local(window, bar, close_center.x(), close_center.y()) == wf.HTCLIENT
        brand = window.top_bar_frame.findChildren(type(window.top_device_label))[0]
        brand_pos = brand.mapTo(window, brand.rect().center())
        assert wf.hit_test_local(window, bar, brand_pos.x(), brand_pos.y()) == wf.HTCAPTION

        assert wf.hit_test_local(window, bar, 1, 1) == wf.HTTOPLEFT
        assert wf.hit_test_local(window, bar, window.width() - 1, 1) == wf.HTTOPRIGHT
        assert wf.hit_test_local(window, bar, 2, window.height() // 2) == wf.HTLEFT

        # 最大化/还原按钮切换窗口状态与图标提示
        monkeypatch.setattr(window, "isMaximized", lambda: False)
        assert wf.hit_test_local(window, bar, 2, 2) == wf.HTTOPLEFT
        monkeypatch.setattr(window, "isMaximized", lambda: True)
        assert wf.hit_test_local(window, bar, 2, 2) == wf.HTCAPTION
        assert wf.hit_test_local(window, bar, 2, 120) is None

        monkeypatch.setattr(window, "isMaximized", lambda: True)
        window._update_max_button()
        assert window._win_max_btn.toolTip() == "还原"
        monkeypatch.setattr(window, "isMaximized", lambda: False)
        window._update_max_button()
        assert window._win_max_btn.toolTip() == "最大化"

        # nativeEvent 层：WM_GETMINMAXINFO 与 WM_NCHITTEST 直接走窗口接口
        mmp = wf._MINMAXINFO()
        msg = wintypes.MSG(message=wf.WM_GETMINMAXINFO, lParam=ctypes.addressof(mmp))
        handled = window.nativeEvent(b"windows_generic_MSG", ctypes.addressof(msg))
        assert handled[0] is True
        assert mmp.ptMaxSize.x > 0 and mmp.ptMaxSize.y > 0
        assert mmp.ptMinTrackSize.x > 0 and mmp.ptMinTrackSize.y > 0
    finally:
        window.close()


def test_window_close_button_triggers_close(make_window):
    window = make_window()
    window.show()
    window._win_close_btn.click()
    assert not window.isVisible()
