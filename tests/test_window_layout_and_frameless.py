import ctypes
import os
import sys
from ctypes import wintypes
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, Qt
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


def _send_mouse(target, event_type, global_pos):
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QMouseEvent

    local = QPointF(target.mapFromGlobal(global_pos))
    ev = QMouseEvent(event_type, local, QPointF(global_pos), Qt.LeftButton, Qt.LeftButton if event_type != QEvent.Type.MouseButtonRelease else Qt.NoButton, Qt.NoModifier)
    QApplication.sendEvent(target, ev)


def test_window_drag_double_click_and_resize_manual_fallback(make_window, monkeypatch):
    window = make_window()
    try:
        window.show()
        assert window.windowFlags() & Qt.FramelessWindowHint
        assert window.top_bar_frame.height() == 48

        class NoNativeHandle:
            def startSystemMove(self):
                return False

            def startSystemResize(self, edges):
                return False

        monkeypatch.setattr(window, "windowHandle", lambda: NoNativeHandle())
        window.setGeometry(200, 200, 1300, 900)

        # 1. 按住顶栏标题文字拖动窗口
        brand = window.top_bar_frame.findChild(type(window.top_device_label), "brandTitle")
        start_g = brand.mapToGlobal(brand.rect().center())
        _send_mouse(brand, QEvent.Type.MouseButtonPress, start_g)
        assert window._drag_offset is not None
        _send_mouse(brand, QEvent.Type.MouseMove, start_g + QPoint(120, 60))
        assert (window.x(), window.y()) == (320, 260)
        _send_mouse(brand, QEvent.Type.MouseButtonRelease, start_g + QPoint(120, 60))
        assert window._drag_offset is None

        # 2. 顶栏空白双击最大化/还原；点在页签上不触发拖动或双击最大化
        monkeypatch.setattr(window, "_win_max_btn", window._win_max_btn)
        _send_mouse(brand, QEvent.Type.MouseButtonDblClick, brand.mapToGlobal(brand.rect().center()))
        assert window.windowState() & Qt.WindowMaximized
        _send_mouse(brand, QEvent.Type.MouseButtonDblClick, brand.mapToGlobal(brand.rect().center()))
        assert not (window.windowState() & Qt.WindowMaximized)

        window.setGeometry(200, 200, 1300, 900)
        # 3. 左上角缩放（原点跟随鼠标、宽高都变）
        corner_g = window.mapToGlobal(QPoint(2, 2))
        _send_mouse(window, QEvent.Type.MouseButtonPress, corner_g)
        assert window._resize_state is not None
        _send_mouse(window, QEvent.Type.MouseMove, corner_g + QPoint(-40, -30))
        assert window.width() == pytest.approx(1340, abs=2)
        assert window.height() == pytest.approx(930, abs=2)
        _send_mouse(window, QEvent.Type.MouseButtonRelease, corner_g + QPoint(-40, -30))
        assert window._resize_state is None

        # 4. 拖动右边界缩小不越过最小窗口宽度
        window.setGeometry(200, 200, 1300, 900)
        right_g = window.mapToGlobal(QPoint(window.width() - 2, 300))
        _send_mouse(window, QEvent.Type.MouseButtonPress, right_g)
        _send_mouse(window, QEvent.Type.MouseMove, right_g + QPoint(-3000, 0))
        assert window.width() >= window.minimumWidth()
        assert window.x() == 200
        _send_mouse(window, QEvent.Type.MouseButtonRelease, right_g)

        # 5. 最大化时边缘不再触发缩放
        monkeypatch.setattr(window, "isMaximized", lambda: True)
        assert not wf.resize_edges_at(window, 2, 2)
        assert win_native_mmp_ok(window)
    finally:
        window.close()


def win_native_mmp_ok(window):
    mmp = wf._MINMAXINFO()
    msg = wintypes.MSG(message=wf.WM_GETMINMAXINFO, lParam=ctypes.addressof(mmp))
    handled = window.nativeEvent(b"windows_generic_MSG", ctypes.addressof(msg))
    return handled[0] is True and mmp.ptMaxSize.x > 0 and mmp.ptMaxSize.y > 0 and mmp.ptMinTrackSize.x > 0


def test_window_uses_qt_native_system_move_and_resize_when_available(make_window, monkeypatch):
    window = make_window()
    calls = []

    class NativeHandle:
        def startSystemMove(self):
            calls.append("move")
            return True

        def startSystemResize(self, edges):
            calls.append(("resize", bool(edges)))
            return True

    monkeypatch.setattr(window, "windowHandle", lambda: NativeHandle())
    try:
        window.show()
        window._begin_drag(QPoint(300, 20))
        window._begin_resize(Qt.Edge.RightEdge | Qt.Edge.BottomEdge, QPoint(1500, 1000))
        assert calls == ["move", ("resize", True)]
        assert window._drag_offset is None and window._resize_state is None
    finally:
        window.close()


def test_cursor_shapes_and_event_filter_removed_after_close(make_window):
    assert wf.cursor_shape_for_edges(Qt.Edge.LeftEdge) == Qt.CursorShape.SizeHorCursor
    assert wf.cursor_shape_for_edges(Qt.Edge.TopEdge | Qt.Edge.LeftEdge) == Qt.CursorShape.SizeFDiagCursor

    window = make_window()
    window.show()
    window._win_close_btn.click()
    assert not window.isVisible()
    assert window._border_cursor_overridden is False
