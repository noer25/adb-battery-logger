import ctypes
import math
import re
import sys
import time
from datetime import datetime
from pathlib import Path

import pyqtgraph as pg
from PySide6.QtCore import QEvent, QPoint, QRect, QTimer, Qt
from PySide6.QtGui import QColor, QCursor, QFont, QIcon, QPalette
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QStyle,
    QSystemTrayIcon,
    QTabBar,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from .adb import ADBClient, ADBError, find_adb
from .charging import (
    ChargingSession,
    find_resumable_session,
    format_charge_duration,
    is_charging,
    is_unplugged,
    power_mode,
)
from .exporter import export_charging_session, export_session
from . import win_frameless
from .pairing_dialog import PairingDialog
from .paths import exports_root, resource_path
from .session import RecordingSession, _elapsed_between, now_cn
from .settings import SettingsStore
from .speed_curve import chart_axis_limits, event_curve_for_session, format_curve_level
from .template_settings_dialog import TemplateSettingsDialog
from .templates import TemplateManager, format_duration
from .ui_theme import (
    DEFAULT_THEME,
    GREEN,
    THEME_NAMES,
    ToggleCheckBox,
    app_stylesheet,
    apply_application_theme,
    current_palette,
    current_theme,
    icon,
    icon_label,
    icon_pixmap,
    legend_dash,
    normalize_theme,
    refresh_theme_widgets,
    set_bound_icon,
    set_pill,
    set_property,
    style_pill,
    theme_signals,
    theme_swatch_icon,
)
from .ui_widgets import (
    DeviceCard,
    HeaderInfo,
    HeaderTimer,
    LogView,
    StatCard,
    accent_title,
    card_frame,
    field_label,
    pill_label,
    section_label,
)
from .workers import ADBActionWorker, BatteryWorker

CHART_COLORS = ("#E4002B", "#0F9F6B", "#3B6FE8")

_DETACHED_THREADS: set = set()


def _track_detached_thread(worker) -> None:
    """线程尚未退出时与即将销毁的父对象解除父子关系，保留引用直到其自然结束。"""
    _DETACHED_THREADS.add(worker)
    worker.finished.connect(lambda w=worker: _DETACHED_THREADS.discard(w))


def _format_clock(seconds: float) -> str:
    total = max(0, int(seconds))
    minutes, sec = divmod(total, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02d}:{minutes:02d}:{sec:02d}"


def _soft_wrap_path(text: str) -> str:
    """在路径分隔符后插入不可见断行点，避免长路径的单个“单词”撑大侧栏最小宽度。"""
    return text.replace("\\", "\\\u200b").replace("/", "/\u200b").replace("_", "_\u200b")


def _style_chart(widget: pg.PlotWidget, y_text: str | None = None, x_text: str | None = None) -> None:
    """按当前全局主题刷新 pyqtgraph 坐标轴、文字与背景；未传标签时保留原标签。"""
    palette = current_palette()
    plot = widget.getPlotItem()
    plot.setMenuEnabled(False)
    plot.hideButtons()
    plot.setContentsMargins(2, 2, 8, 2)
    for side in ("left", "bottom"):
        axis = plot.getAxis(side)
        axis.setPen(pg.mkPen(palette.axis_line, width=1))
        axis.setTextPen(pg.mkPen(palette.secondary))
        axis.setTickPen(pg.mkPen(palette.axis_tick))
        axis.setStyle(tickLength=-4, tickFont=QFont("Microsoft YaHei UI", 8))
        axis.label.setFont(QFont("Microsoft YaHei UI", 8))
        axis.label.setDefaultTextColor(QColor(palette.muted))
        label_text = y_text if side == "left" else x_text
        axis.setLabel(axis.labelText if label_text is None else label_text)
    plot.showGrid(x=True, y=True, alpha=0.08)
    if x_text is not None:
        plot.getAxis("bottom").setLabel(x_text)
    widget.setBackground(QColor(palette.surface))
    for side in ("top", "right"):
        plot.getAxis(side).setStyle(showValues=False, tickLength=0)
        plot.getAxis(side).setPen(pg.mkPen(palette.surface))


def flash_window_without_foreground(hwnd: int, flash_times: int = 5) -> bool:
    """使用 FlashWindowEx 闪烁任务栏按钮，但不强制抢走当前前台窗口。"""
    if sys.platform != "win32" or not hwnd:
        return False

    class FLASHWINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", ctypes.c_uint),
            ("hwnd", ctypes.c_void_p),
            ("dwFlags", ctypes.c_uint),
            ("uCount", ctypes.c_uint),
            ("dwTimeout", ctypes.c_uint),
        ]

    info = FLASHWINFO()
    info.cbSize = ctypes.sizeof(FLASHWINFO)
    info.hwnd = hwnd
    info.dwFlags = 0x00000003 | 0x0000000C  # FLASHW_ALL | FLASHW_TIMERNOFG
    info.uCount = flash_times
    info.dwTimeout = 0
    try:
        return bool(ctypes.windll.user32.FlashWindowEx(ctypes.byref(info)))
    except Exception:
        return False


class MainWindow(QMainWindow):
    _handles_theme_descendants = True

    def __init__(self):
        super().__init__()
        self.setWindowFlag(Qt.FramelessWindowHint, True)
        self._frameless_configured = False
        self._drag_offset: QPoint | None = None
        self._resize_state = None
        self._border_cursor_overridden = False
        self._border_cursor_shape = None
        self.setWindowTitle("ADB 电量记录仪")
        self.setWindowIcon(QIcon(str(resource_path("assets", "icons", "app.png"))))
        self.resize(1440, 900)
        self.setMinimumSize(1180, 720)
        self.settings_store = SettingsStore()
        self.settings = self.settings_store.load()
        self._theme = normalize_theme(self.settings.get("theme", DEFAULT_THEME))
        self.settings["theme"] = self._theme
        app = QApplication.instance()
        if app is not None and (current_theme() != self._theme or not app.styleSheet()):
            apply_application_theme(app, self._theme)
        self.template_manager = TemplateManager()
        self.serial = None
        self.session = None
        self.charge_session = None
        self.worker = None
        self.charge_worker = None
        self._action_workers: set = set()
        self._closing = False
        self._charging_model_pending = False
        self.exporting = False
        self.charge_exporting = False
        self.sample_history = []
        self.charge_history = []
        self.charge_event_results = []
        self.read_error_count = 0
        self.charge_error_count = 0
        self._reminded_stage = None
        self._alert_dialog = None
        self._charge_auto_stopped = False
        self._charge_seen_power_connected = False
        self.tray_icon = None
        try:
            self.adb_path = find_adb()
        except ADBError:
            self.adb_path = None

        self._build_ui()
        self._setup_tray_icon()
        self._reload_templates()
        self._load_settings()
        self.theme_combo.currentIndexChanged.connect(self._on_theme_combo_changed)
        theme_signals().themeChanged.connect(self._on_global_theme_changed)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(500)
        if not self.adb_path:
            self.connection_status.setText("未找到 ADB，请检查软件组件。")
            self.log("未找到 ADB，配对、连接和采集不可用。")
        if self.template_manager.load_warning:
            self.log(self.template_manager.load_warning)

    def _ensure_frameless_configured(self) -> None:
        if self._frameless_configured or sys.platform != "win32":
            return
        hwnd = int(self.winId())
        if hwnd:
            self._frameless_configured = True
            win_frameless.apply_frameless_attributes(hwnd)

    def showEvent(self, event) -> None:
        self._ensure_frameless_configured()
        super().showEvent(event)

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.Type.WindowStateChange:
            self._update_max_button()
        super().changeEvent(event)

    def nativeEvent(self, eventType, message):
        if sys.platform == "win32" and message:
            try:
                self._ensure_frameless_configured()
                handled = win_frameless.handle_native_message(self, message)
                if handled is not None:
                    return handled
            except Exception:
                pass
        return super().nativeEvent(eventType, message)

    def _in_top_bar(self, local: QPoint) -> bool:
        bar = getattr(self, "top_bar_frame", None)
        if bar is None:
            return False
        return bar.rect().contains(bar.mapFromGlobal(self.mapToGlobal(local)))

    def _point_on_interactive(self, local: QPoint) -> bool:
        widget = self.childAt(local)
        while widget is not None and widget is not self:
            if isinstance(widget, (QPushButton, QTabBar, QLineEdit, QComboBox)):
                return True
            widget = widget.parentWidget()
        return False

    def _begin_drag(self, global_pos: QPoint) -> None:
        self._drag_offset = None
        if self.isMaximized():
            return
        handle = self.windowHandle()
        if handle is not None:
            try:
                if handle.startSystemMove():
                    return
            except Exception:
                pass
        self._drag_offset = global_pos - self.pos()

    def _begin_resize(self, edges, global_pos: QPoint) -> None:
        self._resize_state = None
        if not edges or self.isMaximized():
            return
        handle = self.windowHandle()
        if handle is not None:
            try:
                if handle.startSystemResize(edges):
                    return
            except Exception:
                pass
        self._resize_state = (edges, QRect(self.geometry()), global_pos)

    def _apply_manual_resize(self, global_pos: QPoint) -> None:
        if not self._resize_state:
            return
        edges, geom, start_global = self._resize_state
        dx = global_pos.x() - start_global.x()
        dy = global_pos.y() - start_global.y()
        min_w = max(1, self.minimumWidth())
        min_h = max(1, self.minimumHeight())
        left, top, right, bottom = geom.left(), geom.top(), geom.right(), geom.bottom()
        if edges & Qt.Edge.LeftEdge:
            left = min(right - min_w + 1, left + dx)
        elif edges & Qt.Edge.RightEdge:
            right = max(left + min_w - 1, right + dx)
        if edges & Qt.Edge.TopEdge:
            top = min(bottom - min_h + 1, top + dy)
        elif edges & Qt.Edge.BottomEdge:
            bottom = max(top + min_h - 1, bottom + dy)
        self.setGeometry(QRect(left, top, right - left + 1, bottom - top + 1))

    def _set_border_cursor(self, shape) -> None:
        if shape is None:
            self._clear_border_cursor()
            return
        if self._border_cursor_overridden and self._border_cursor_shape != shape:
            QApplication.restoreOverrideCursor()
            self._border_cursor_overridden = False
        if not self._border_cursor_overridden:
            QApplication.setOverrideCursor(QCursor(shape))
            self._border_cursor_overridden = True
            self._border_cursor_shape = shape

    def _clear_border_cursor(self) -> None:
        if self._border_cursor_overridden:
            QApplication.restoreOverrideCursor()
            self._border_cursor_overridden = False
            self._border_cursor_shape = None

    def eventFilter(self, watched, event) -> bool:
        if self._closing or not isinstance(watched, QWidget) or not (watched is self or self.isAncestorOf(watched)):
            return super().eventFilter(watched, event)

        event_type = event.type()
        if event_type == QEvent.Type.Leave and watched is self:
            self._clear_border_cursor()
            return False

        if event_type == QEvent.Type.MouseMove and self._drag_offset is not None:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            return True
        if event_type == QEvent.Type.MouseMove and self._resize_state is not None:
            self._apply_manual_resize(event.globalPosition().toPoint())
            return True
        if event_type == QEvent.Type.MouseButtonRelease and (self._drag_offset is not None or self._resize_state is not None):
            self._drag_offset = None
            self._resize_state = None
            return True

        if event_type not in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick, QEvent.Type.MouseMove):
            return super().eventFilter(watched, event)

        local = self.mapFromGlobal(event.globalPosition().toPoint())
        edges = win_frameless.resize_edges_at(self, local.x(), local.y())

        if event_type == QEvent.Type.MouseMove:
            self._set_border_cursor(win_frameless.cursor_shape_for_edges(edges))
            return False

        if event.button() != Qt.LeftButton:
            return super().eventFilter(watched, event)

        if event_type == QEvent.Type.MouseButtonPress:
            if edges:
                self._begin_resize(edges, event.globalPosition().toPoint())
                return True
            if self._in_top_bar(local) and not self._point_on_interactive(local) and not self.isMaximized():
                self._begin_drag(event.globalPosition().toPoint())
                return True
            return False

        if event_type == QEvent.Type.MouseButtonDblClick:
            if self._in_top_bar(local) and not self._point_on_interactive(local):
                self._drag_offset = None
                self._toggle_maximize()
                return True
        return super().eventFilter(watched, event)

    def _toggle_maximize(self) -> None:
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()
        self._update_max_button()

    def _update_max_button(self) -> None:
        button = getattr(self, "_win_max_btn", None)
        if button is None:
            return
        maximized = self.isMaximized()
        button.setIcon(icon("win-restore" if maximized else "win-max", "#4A566B", 14))
        button.setToolTip("还原" if maximized else "最大化")

    def _build_ui(self) -> None:
        self._apply_stylesheet()
        central = QWidget()
        central.setObjectName("appRoot")
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._build_top_bar())

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        self.side_stack = QStackedWidget()
        self.side_stack.setObjectName("sideStack")
        self.side_stack.addWidget(self._build_left_sidebar())
        self.side_stack.addWidget(self._build_left_sidebar(charging=True))
        body.addWidget(self.side_stack)
        body.addWidget(self._build_right_panel(), 1)
        body.addWidget(self._build_log_panel(), 0)
        root.addLayout(body, 1)
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)
        self._sync_state_controls()

    def _build_top_bar(self) -> QWidget:
        bar = QFrame()
        bar.setObjectName("topBar")
        bar.setFixedHeight(48)
        self.top_bar_frame = bar
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(14, 0, 6, 0)
        layout.setSpacing(8)

        logo = QLabel()
        logo.setFixedSize(24, 24)
        logo.setPixmap(QIcon(str(resource_path("assets", "icons", "app.png"))).pixmap(24, 24))
        layout.addWidget(logo, 0, Qt.AlignVCenter)
        title = QLabel("ADB 电量记录仪")
        title.setObjectName("brandTitle")
        title.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        layout.addWidget(title, 0, Qt.AlignVCenter)
        badge = QLabel("ANDROID DEVICE MONITOR")
        badge.setObjectName("brandBadge")
        badge.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        layout.addWidget(badge, 0, Qt.AlignVCenter)
        layout.addSpacing(18)

        self.mode_tabs = QTabBar()
        self.mode_tabs.setObjectName("modeTabs")
        self.mode_tabs.addTab("耗电记录")
        self.mode_tabs.addTab("充电记录")
        self.mode_tabs.setExpanding(False)
        self.mode_tabs.setDrawBase(False)
        self.mode_tabs.setUsesScrollButtons(False)
        self.mode_tabs.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.mode_tabs.setCursor(Qt.PointingHandCursor)
        self.mode_tabs.currentChanged.connect(self._on_mode_changed)
        layout.addWidget(self.mode_tabs, 0, Qt.AlignVCenter)

        layout.addStretch(1)

        chip = QFrame()
        chip.setObjectName("deviceChip")
        chip.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Maximum)
        chip_layout = QHBoxLayout(chip)
        chip_layout.setContentsMargins(10, 4, 12, 4)
        chip_layout.setSpacing(6)
        icon_holder = icon_label("phone", "@secondary", 13)
        icon_holder.setFixedSize(13, 13)
        chip_layout.addWidget(icon_holder, 0, Qt.AlignVCenter)
        self.top_device_label = QLabel("未连接设备")
        self.top_device_label.setObjectName("deviceChipText")
        self.top_device_label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        chip_layout.addWidget(self.top_device_label, 0, Qt.AlignVCenter)
        self.top_device_pill = pill_label("muted", "未连接")
        chip_layout.addWidget(self.top_device_pill, 0, Qt.AlignVCenter)
        layout.addWidget(chip, 0, Qt.AlignVCenter)

        layout.addSpacing(6)
        theme_label = QLabel("主题")
        theme_label.setObjectName("themeLabel")
        layout.addWidget(theme_label, 0, Qt.AlignVCenter)
        self.theme_combo = QComboBox()
        self.theme_combo.setObjectName("themeCombo")
        self.theme_combo.setFixedWidth(124)
        for theme_name in THEME_NAMES:
            self.theme_combo.addItem(theme_swatch_icon(theme_name), theme_name, theme_name)
        theme_index = self.theme_combo.findData(self._theme)
        self.theme_combo.setCurrentIndex(theme_index if theme_index >= 0 else 0)
        self.theme_combo.setToolTip("全局界面主题配色（RED / BLUE），选择后自动保存")
        self.theme_combo.setCursor(Qt.PointingHandCursor)
        layout.addWidget(self.theme_combo, 0, Qt.AlignVCenter)

        layout.addSpacing(6)
        self._win_min_btn = QPushButton()
        self._win_min_btn.setObjectName("windowMinButton")
        self._win_min_btn.setFixedSize(42, 32)
        self._win_min_btn.setIcon(icon("win-min", "#4A566B", 14))
        self._win_min_btn.setToolTip("最小化")
        self._win_min_btn.setCursor(Qt.PointingHandCursor)
        self._win_min_btn.clicked.connect(self.showMinimized)

        self._win_max_btn = QPushButton()
        self._win_max_btn.setObjectName("windowMaxButton")
        self._win_max_btn.setFixedSize(42, 32)
        self._win_max_btn.setIcon(icon("win-max", "#4A566B", 14))
        self._win_max_btn.setToolTip("最大化")
        self._win_max_btn.setCursor(Qt.PointingHandCursor)
        self._win_max_btn.clicked.connect(self._toggle_maximize)

        self._win_close_btn = QPushButton()
        self._win_close_btn.setObjectName("windowCloseButton")
        self._win_close_btn.setFixedSize(42, 32)
        self._win_close_btn.setIcon(icon("win-close", "#D00026", 14))
        self._win_close_btn.setToolTip("关闭")
        self._win_close_btn.setCursor(Qt.PointingHandCursor)
        self._win_close_btn.clicked.connect(self.close)

        for button in (self._win_min_btn, self._win_max_btn, self._win_close_btn):
            layout.addWidget(button, 0, Qt.AlignVCenter)
        return bar

    def _side_scroll(self, widget: QWidget) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setObjectName("sideScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(widget)
        return scroll

    def _side_connection_section(self, layout: QVBoxLayout, charging: bool) -> None:
        """侧栏顶部的 ADB 连接区：两个页签的侧栏各自拥有独立控件，互不复用。"""
        layout.addWidget(section_label("ADB 连接与充电配置" if charging else "ADB 连接与测试配置"))

        address_input = QLineEdit()
        address_input.setPlaceholderText("IP:连接端口，例如 192.168.1.8:41123")
        address_input.editingFinished.connect(lambda c=charging: self._on_address_edited(c))
        layout.addWidget(field_label("连接地址"))
        layout.addWidget(address_input)

        conn_row = QHBoxLayout()
        conn_row.setSpacing(6)
        pair_button = QPushButton("配对引导")
        pair_button.setObjectName("sideGhostButton")
        pair_button.setIcon(icon("link", "#4A566B", 13))
        pair_button.setCursor(Qt.PointingHandCursor)
        connect_button = QPushButton("连接")
        connect_button.setObjectName("sideDarkButton")
        connect_button.setIcon(icon("wifi", "#FFFFFF", 13))
        connect_button.setCursor(Qt.PointingHandCursor)
        pair_button.clicked.connect(lambda _checked=False, c=charging: self.open_pairing(c))
        connect_button.clicked.connect(lambda _checked=False, c=charging: self.connect_phone(c))
        conn_row.addWidget(pair_button, 1)
        conn_row.addWidget(connect_button, 1)
        layout.addLayout(conn_row)

        refresh_port_button = QPushButton("刷新无线端口")
        refresh_port_button.setObjectName("linkButton")
        set_bound_icon(refresh_port_button, "refresh", "@accent", 12)
        refresh_port_button.setCursor(Qt.PointingHandCursor)
        refresh_port_button.setToolTip("已连接过但无线调试端口变化导致连接被拒绝时，读取手机当前端口并重新连接")
        refresh_port_button.clicked.connect(lambda _checked=False, c=charging: self.refresh_wireless_port(c))
        port_row = QHBoxLayout()
        port_row.setContentsMargins(0, 0, 0, 0)
        port_row.addStretch(1)
        port_row.addWidget(refresh_port_button)
        layout.addLayout(port_row)

        layout.addSpacing(4)
        layout.addWidget(section_label("已连接设备"))
        device_card = DeviceCard()
        layout.addWidget(device_card)
        connection_status = QLabel("尚未连接")
        connection_status.setObjectName("statusBox")
        connection_status.setWordWrap(True)
        layout.addWidget(connection_status)

        if charging:
            self.charge_address_input = address_input
            self.charge_pair_button = pair_button
            self.charge_connect_button = connect_button
            self.charge_refresh_port_button = refresh_port_button
            self.charge_device_card = device_card
            self.charge_connection_status = connection_status
        else:
            self.address_input = address_input
            self.pair_button = pair_button
            self.connect_button = connect_button
            self.refresh_port_button = refresh_port_button
            self.device_card = device_card
            self.connection_status = connection_status

    def _side_link_widgets(self, charging: bool) -> tuple[QLineEdit, QPushButton, QPushButton, QLabel, DeviceCard]:
        if charging:
            return (
                self.charge_address_input,
                self.charge_connect_button,
                self.charge_refresh_port_button,
                self.charge_connection_status,
                self.charge_device_card,
            )
        return (
            self.address_input,
            self.connect_button,
            self.refresh_port_button,
            self.connection_status,
            self.device_card,
        )

    def _build_left_sidebar(self, charging: bool = False) -> QWidget:
        panel = QWidget()
        panel.setObjectName("sidePanel")
        outer = QVBoxLayout(panel)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        content = QWidget()
        content.setObjectName("sidePanel")
        layout = QVBoxLayout(content)
        layout.setContentsMargins(14, 10, 14, 8)
        layout.setSpacing(4)

        self._side_connection_section(layout, charging)

        layout.addSpacing(4)
        footer_widgets: list[QWidget] = []

        if not charging:
            layout.addWidget(section_label("测试预设"))

            self.model_input = QLineEdit()
            self.model_input.setPlaceholderText("例如 Xiaomi 15 Pro")
            self.tester_input = QLineEdit()
            self.tester_input.setPlaceholderText("测试人姓名（选填）")
            self.test_type_combo = QComboBox()
            self.test_type_combo.currentIndexChanged.connect(self._update_template_plan)
            self.interval_combo = QComboBox()
            for seconds in (1, 2, 5, 10):
                self.interval_combo.addItem(f"{seconds} 秒", seconds)
            preset_grid = QGridLayout()
            preset_grid.setContentsMargins(0, 0, 0, 0)
            preset_grid.setHorizontalSpacing(8)
            preset_grid.setVerticalSpacing(2)
            preset_grid.setColumnStretch(0, 1)
            preset_grid.setColumnStretch(1, 1)
            preset_grid.addWidget(field_label("设备型号"), 0, 0)
            preset_grid.addWidget(field_label("测试人"), 0, 1)
            preset_grid.addWidget(self.model_input, 1, 0)
            preset_grid.addWidget(self.tester_input, 1, 1)
            preset_grid.addWidget(field_label("测试模板"), 2, 0)
            preset_grid.addWidget(field_label("采样间隔"), 2, 1)
            preset_grid.addWidget(self.test_type_combo, 3, 0)
            preset_grid.addWidget(self.interval_combo, 3, 1)
            layout.addLayout(preset_grid)

            self.template_menu = QMenu(self)
            self.download_template_action = self.template_menu.addAction(
                icon("download", "#4A566B", 13), "下载当前模板"
            )
            self.edit_template_action = self.template_menu.addAction(
                icon("sliders", "#4A566B", 13), "编辑当前模板"
            )
            self.delete_template_action = self.template_menu.addAction(
                icon("trash", "#D00026", 13), "删除当前模板"
            )
            self.template_menu.addSeparator()
            self.import_template_action = self.template_menu.addAction(
                icon("plus", "#4A566B", 13), "导入新模板"
            )
            self.restore_builtin_action = self.template_menu.addAction(
                icon("refresh", "#4A566B", 13), "恢复内置模板"
            )
            self.download_template_action.setToolTip("把当前选中的模板另存为空白 Excel 文件")
            self.edit_template_action.setToolTip("修改当前模板的名称、阶段持续时间和导出内容")
            self.import_template_action.setToolTip("从 .xlsx 文件导入新的测试模板")
            self.restore_builtin_action.setToolTip("重新显示已删除的内置模板，原有名称和时长设置保留")
            self.download_template_action.triggered.connect(self.download_current_template)
            self.edit_template_action.triggered.connect(self.edit_current_template)
            self.delete_template_action.triggered.connect(self.delete_current_template)
            self.import_template_action.triggered.connect(self.import_template)
            self.restore_builtin_action.triggered.connect(self.restore_builtin_templates)
            self.template_menu.aboutToShow.connect(self._sync_template_menu_actions)
            self.template_settings_button = QPushButton("模板设置菜单")
            self.template_settings_button.setObjectName("sideMenuButton")
            self.template_settings_button.setIcon(icon("sliders", "#4A566B", 13))
            self.template_settings_button.setMenu(self.template_menu)
            self.template_settings_button.setCursor(Qt.PointingHandCursor)
            layout.addWidget(self.template_settings_button)

            layout.addSpacing(4)
            layout.addWidget(section_label("测试控制"))
            self.stage_status = QLabel("未开始测试")
            self.stage_status.setObjectName("statusBox")
            self.stage_status.setWordWrap(True)
            layout.addWidget(self.stage_status)
            self.backup_status = QLabel("开始测试后显示自动备份位置")
            self.backup_status.setObjectName("statusText")
            self.backup_status.setWordWrap(True)
            self.backup_status.setMinimumWidth(0)
            self.backup_status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Minimum)
            self.backup_status.setTextInteractionFlags(Qt.TextSelectableByMouse)
            layout.addWidget(self.backup_status)

            self.start_button = QPushButton("开始测试")
            self.start_button.setObjectName("primaryButton")
            self.start_button.setIcon(icon("play", "#FFFFFF", 13))
            self.end_stage_button = QPushButton("结束本阶段")
            self.end_stage_button.setIcon(icon("flag", "#2A3548", 13))
            self.begin_stage_button = QPushButton("开始下一阶段")
            self.begin_stage_button.setObjectName("darkButton")
            self.begin_stage_button.setIcon(icon("next", "#FFFFFF", 13))
            self.stop_button = QPushButton("停止测试")
            self.stop_button.setToolTip("停止当前模式的测试 / 记录")
            self.stop_button.setObjectName("stopButton")
            self.stop_button.setIcon(icon("stop", "#D00026", 12))
            self.export_button = QPushButton("导出 Excel")
            self.export_button.setToolTip("导出当前模式的结果 Excel")
            self.export_button.setObjectName("exportButton")
            self.export_button.setIcon(icon("download", "#2B3648", 13))
            for button in (
                self.start_button,
                self.end_stage_button,
                self.begin_stage_button,
                self.stop_button,
                self.export_button,
            ):
                button.setCursor(Qt.PointingHandCursor)
            self.start_button.clicked.connect(lambda: self.start_test())
            self.end_stage_button.clicked.connect(self.end_current_stage)
            self.begin_stage_button.clicked.connect(self.start_next_stage)
            self.stop_button.clicked.connect(lambda: self.stop_test())
            self.export_button.clicked.connect(lambda: self.export_excel())
            self.end_stage_button.setEnabled(False)
            self.begin_stage_button.setEnabled(False)
            self.stop_button.setEnabled(False)
            self.export_button.setEnabled(False)
            stage_row = QHBoxLayout()
            stage_row.setSpacing(6)
            stage_row.addWidget(self.end_stage_button, 1)
            stage_row.addWidget(self.begin_stage_button, 1)
            footer_widgets = [
                self.start_button,
                self.end_stage_button,
                self.begin_stage_button,
                self.stop_button,
                self.export_button,
            ]
            self._discharge_footer_layout = (outer, layout, stage_row)
        else:
            layout.addWidget(section_label("充电记录设置"))

            self.charge_tester_input = QLineEdit()
            self.charge_tester_input.setPlaceholderText("充电测试人姓名（选填）")
            self.charge_tester_input.editingFinished.connect(self.save_settings)
            self.charge_interval_combo = QComboBox()
            for seconds in (1, 2, 5, 10):
                self.charge_interval_combo.addItem(f"{seconds} 秒", seconds)
            self.charge_interval_combo.currentIndexChanged.connect(self.save_settings)
            preset_grid = QGridLayout()
            preset_grid.setContentsMargins(0, 0, 0, 0)
            preset_grid.setHorizontalSpacing(8)
            preset_grid.setVerticalSpacing(2)
            preset_grid.setColumnStretch(0, 1)
            preset_grid.setColumnStretch(1, 1)
            preset_grid.addWidget(field_label("充电测试人"), 0, 0)
            preset_grid.addWidget(field_label("充电采样间隔"), 0, 1)
            preset_grid.addWidget(self.charge_tester_input, 1, 0)
            preset_grid.addWidget(self.charge_interval_combo, 1, 1)
            layout.addLayout(preset_grid)

            self.charge_follow_checkbox = ToggleCheckBox("继续记录：检测到上次未结束的充电区间时自动接续")
            self.charge_follow_checkbox.setChecked(True)
            self.charge_follow_checkbox.toggled.connect(self._on_charge_follow_toggled)
            self.charge_auto_stop_checkbox = ToggleCheckBox("充电断开自动停止：检测到不再连接电源时自动停止并保存")
            self.charge_auto_stop_checkbox.setChecked(True)
            self.charge_auto_stop_checkbox.setToolTip("开启后，最新采样显示手机已不再连接电源时，将自动停止充电记录并保存已采集数据。")
            self.charge_auto_stop_checkbox.toggled.connect(self.save_settings)
            for toggle in (self.charge_follow_checkbox, self.charge_auto_stop_checkbox):
                toggle.setMinimumWidth(0)
                toggle.setMaximumWidth(264)
                toggle.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
                layout.addWidget(toggle)

            layout.addSpacing(4)
            layout.addWidget(section_label("记录控制"))
            self.charge_status = QLabel("等待开始充电记录")
            self.charge_status.setObjectName("statusBox")
            self.charge_status.setWordWrap(True)
            self.charge_status.setTextInteractionFlags(Qt.TextSelectableByMouse)
            layout.addWidget(self.charge_status)
            self.charge_backup_status = QLabel("开始记录后显示自动备份位置")
            self.charge_backup_status.setObjectName("statusText")
            self.charge_backup_status.setWordWrap(True)
            self.charge_backup_status.setMinimumWidth(0)
            self.charge_backup_status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Minimum)
            self.charge_backup_status.setTextInteractionFlags(Qt.TextSelectableByMouse)
            layout.addWidget(self.charge_backup_status)

            self.charge_start_button = QPushButton("开始充电记录")
            self.charge_start_button.setObjectName("primaryButton")
            self.charge_start_button.setIcon(icon("bolt", "#FFFFFF", 13))
            self.charge_stop_button = QPushButton("停止充电记录")
            self.charge_stop_button.setObjectName("stopButton")
            self.charge_stop_button.setIcon(icon("stop", "#D00026", 12))
            self.charge_stop_button.setToolTip("停止当前充电记录并保存已采集数据")
            self.charge_export_button = QPushButton("导出充电记录 Excel")
            self.charge_export_button.setObjectName("exportButton")
            self.charge_export_button.setIcon(icon("download", "#2B3648", 13))
            for button in (
                self.charge_start_button,
                self.charge_stop_button,
                self.charge_export_button,
            ):
                button.setCursor(Qt.PointingHandCursor)
            self.charge_start_button.clicked.connect(lambda: self.start_charging())
            self.charge_stop_button.clicked.connect(lambda: self.stop_charging())
            self.charge_export_button.clicked.connect(lambda: self.export_charge_excel())
            self.charge_stop_button.setEnabled(False)
            self.charge_export_button.setEnabled(False)
            footer_widgets = [
                self.charge_start_button,
                self.charge_stop_button,
                self.charge_export_button,
            ]
            self._charge_footer_layout = (outer, layout, footer_widgets)

        scroll = self._side_scroll(content)
        scroll.setFixedWidth(296)
        outer.addWidget(scroll, 1)

        footer = self._build_side_footer(charging, footer_widgets)
        outer.addWidget(footer)
        if charging:
            self.charge_side_scroll = scroll
            self.charge_side_footer = footer
        else:
            self.side_footer = footer
        return panel

    def _build_side_footer(self, charging: bool, buttons: list[QWidget]) -> QFrame:
        footer = QFrame()
        footer.setObjectName("sideFooter")
        footer_layout = QVBoxLayout(footer)
        footer_layout.setContentsMargins(14, 6, 14, 10)
        footer_layout.setSpacing(5)
        if charging:
            for button in buttons:
                footer_layout.addWidget(button)
            return footer
        stage_row = self._discharge_footer_layout[2]
        footer_layout.addWidget(buttons[0])
        footer_layout.addLayout(stage_row)
        footer_layout.addWidget(buttons[3])
        footer_layout.addWidget(buttons[4])
        return footer

    def _build_right_panel(self) -> QWidget:
        host = QWidget()
        host.setObjectName("rightPanel")
        host_layout = QVBoxLayout(host)
        host_layout.setContentsMargins(0, 0, 0, 0)
        self.mode_stack = QStackedWidget()
        host_layout.addWidget(self.mode_stack)
        self._build_discharge_page()
        self._build_charging_page()
        return host

    def _center_container(self) -> tuple[QScrollArea, QWidget, QVBoxLayout]:
        content = QWidget()
        content.setObjectName("centerContent")
        layout = QVBoxLayout(content)
        layout.setContentsMargins(14, 13, 14, 13)
        layout.setSpacing(10)
        scroll = QScrollArea()
        scroll.setObjectName("centerScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(content)
        content.setAutoFillBackground(False)
        viewport = scroll.viewport()
        viewport.setObjectName("centerViewport")
        viewport.setAutoFillBackground(False)
        palette = viewport.palette()
        palette.setColor(QPalette.Base, QColor(current_palette().app_bg))
        palette.setColor(QPalette.Window, QColor(current_palette().app_bg))
        viewport.setPalette(palette)
        return scroll, content, layout

    def _build_log_panel(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("logPanel")
        panel.setFixedWidth(252)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(12, 13, 12, 12)
        layout.setSpacing(7)

        heading = QHBoxLayout()
        heading.setSpacing(6)
        heading.addWidget(icon_label("terminal", "@accent", 13))
        heading.addWidget(section_label("实时操作日志"))
        heading.addStretch(1)
        layout.addLayout(heading)

        feed = QHBoxLayout()
        feed.setSpacing(6)
        feed.addWidget(icon_label("terminal", "@secondary", 12))
        feed_title = QLabel("ADB TELEMETRY FEED")
        feed_title.setObjectName("cardTitle")
        feed.addWidget(feed_title)
        feed.addStretch(1)
        feed.addWidget(pill_label("muted", "LOGGING"))
        layout.addLayout(feed)

        self.discharge_log_output = LogView()
        self.charge_log_output = LogView()
        self.log_stack = QStackedWidget()
        self.log_stack.setStyleSheet("QStackedWidget { background: transparent; border: none; }")
        for view in (self.discharge_log_output, self.charge_log_output):
            view.setMinimumHeight(160)
            view.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
            self.log_stack.addWidget(view)
        self.log_output = self.discharge_log_output
        layout.addWidget(self.log_stack, 1)

        layout.addWidget(field_label("退出与交接"))
        exit_button = QPushButton("安全退出软件")
        exit_button.setObjectName("ghostButton")
        exit_button.setIcon(icon("power", "#D00026", 13))
        exit_button.setCursor(Qt.PointingHandCursor)
        exit_button.clicked.connect(self.close)
        layout.addWidget(exit_button)
        return panel

    def _card_heading(self, card_layout: QVBoxLayout, icon_name: str, title: str, subtitle: str = "", right: QWidget | None = None) -> None:
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(icon_label(icon_name, "#6B768B", 14))
        title_label = QLabel(title)
        title_label.setObjectName("cardTitle")
        row.addWidget(title_label)
        if subtitle:
            sub = QLabel(subtitle)
            sub.setObjectName("cardSub")
            row.addWidget(sub)
        row.addStretch(1)
        if right is not None:
            row.addWidget(right)
        card_layout.addLayout(row)

    def _header_bar(self, spec: tuple[str, str], info: list[tuple[str, str]]) -> QFrame:
        """页面顶栏：主题色主操作按钮 + 计时块 + 独立运行状态块 + 采样/阶段（或事件）信息块。"""
        key, scope = spec
        card, bar = card_frame()
        bar.setContentsMargins(14, 10, 14, 10)
        bar.setSpacing(4)
        top = QHBoxLayout()
        top.setSpacing(10)
        primary = QPushButton("开始监测", self)
        primary.setObjectName("startButton")
        primary.setIcon(icon("play", "#FFFFFF", 14))
        primary.setCursor(Qt.PointingHandCursor)
        primary.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        primary.setToolTip(f"开始或控制当前{scope}")
        primary.clicked.connect(self._on_header_primary)
        top.addWidget(primary)

        stage_button = QPushButton("结束本阶段", self)
        stage_button.setObjectName("ghostButton")
        stage_button.setIcon(icon("flag", "#4A566B", 13))
        stage_button.setCursor(Qt.PointingHandCursor)
        stage_button.clicked.connect(self.end_current_stage)
        stage_button.hide()
        top.addWidget(stage_button)
        top.addSpacing(4)

        timer = HeaderTimer("当前阶段用时", self)
        status_info = HeaderInfo("运行状态" if key == "discharge" else "记录状态", "待机", self)
        status_info.setMinimumWidth(64)
        infos: dict[str, HeaderInfo] = {}
        info_widgets: list[HeaderInfo] = []
        for caption, value in info:
            widget = HeaderInfo(caption, value, self)
            infos[caption] = widget
            info_widgets.append(widget)
        widgets: list = [timer, status_info, *info_widgets]
        for index, widget in enumerate(widgets):
            if index > 0:
                sep = field_label("·")
                sep.setAlignment(Qt.AlignCenter)
                sep.setFixedWidth(10)
                top.addWidget(sep, 0, Qt.AlignVCenter)
            top.addWidget(widget, 0, Qt.AlignVCenter)
        top.addStretch(1)
        bar.addLayout(top)
        if not hasattr(self, "_page_headers"):
            self._page_headers: dict[str, dict] = {}
        self._page_headers[key] = {
            "scope": scope,
            "primary": primary,
            "stage_button": stage_button,
            "timer": timer,
            "infos": infos,
            "status": status_info,
        }
        return card

    def _refresh_primary_button(self) -> None:
        """按运行状态刷新两页顶栏的主操作胶囊。"""
        header = getattr(self, "_page_headers", {}).get("discharge")
        if header:
            session = self.session
            active = bool(session and session.active)
            primary = header["primary"]
            stage_button = header["stage_button"]
            if active and session.stage_active:
                primary.setText("结束本阶段")
                primary.setIcon(icon("flag", "#FFFFFF", 13))
                primary.setEnabled(True)
                stage_button.hide()
            elif active:
                primary.setText("开始下一阶段")
                primary.setIcon(icon("next", "#FFFFFF", 14))
                primary.setEnabled(session.current_stage_index < len(session.stage_names))
                stage_button.show()
                stage_button.setEnabled(False)
            else:
                primary.setText("开始监测")
                primary.setIcon(icon("play", "#FFFFFF", 14))
                primary.setEnabled(bool(self.start_button.isEnabled()))
                stage_button.hide()
        header = getattr(self, "_page_headers", {}).get("charging")
        if header:
            active = bool(self.charge_session and self.charge_session.active)
            primary = header["primary"]
            primary.setText("停止充电记录" if active else "开始充电记录")
            primary.setIcon(icon("stop" if active else "bolt", "#FFFFFF", 14))
            primary.setEnabled(bool(self.charge_stop_button.isEnabled() if active else self.charge_start_button.isEnabled()))

    def _sync_state_controls(self) -> None:
        """刷新顶栏按钮与日志视图；耗电侧栏与充电侧栏各自维护自己的停止/导出按钮。"""
        self._discharge_end_stage_button.setEnabled(bool(self.end_stage_button.isEnabled()))
        self._discharge_begin_stage_button.setEnabled(bool(self.begin_stage_button.isEnabled()))
        self._refresh_primary_button()
        self._refresh_header_context()

    def _on_header_primary(self) -> None:
        if self.mode_tabs.currentIndex() == 1:
            if self.charge_session and self.charge_session.active:
                self.stop_charging()
            else:
                self.start_charging()
        else:
            session = self.session
            if not session or not session.active:
                self.start_test()
            elif session.stage_active:
                self.end_current_stage()
            else:
                self.start_next_stage()

    def _current_elapsed(self) -> float:
        if self.mode_tabs.currentIndex() == 1:
            session = self.charge_session
            if session is None:
                return 0.0
            if session.active:
                if session.active_event is not None:
                    return float(session.active_duration_seconds or 0.0)
                return _elapsed_between(session.started_at, now_cn())
            return _elapsed_between(session.started_at, session.ended_at)
        session = self.session
        if session is None:
            return 0.0
        if session.active:
            return float(session.stage_elapsed_seconds or 0.0) if session.stage_active else 0.0
        return _elapsed_between(session.started_at, session.ended_at)

    def _refresh_header_context(self) -> None:
        """刷新两页顶栏的计时、采样数、阶段/事件与顶部设备胶囊。"""
        headers = getattr(self, "_page_headers", None)
        if not headers:
            return
        discharging = bool(self.session and self.session.active)
        charging = bool(self.charge_session and self.charge_session.active)
        model_text = self.model_input.text().strip() or "型号未填写"
        if self.serial:
            self.top_device_label.setText(f"{self.serial} · {model_text}")
            set_pill(self.top_device_pill, "采集中" if (discharging or charging) else "在线", "accent" if (discharging or charging) else "green")
        else:
            self.top_device_label.setText("未连接设备")
            set_pill(self.top_device_pill, "未连接", "muted")

        header = headers.get("discharge")
        if header:
            session = self.session
            active = bool(session and session.active)
            if session is not None:
                if active:
                    elapsed = session.stage_elapsed_seconds if session.stage_active else 0.0
                else:
                    elapsed = _elapsed_between(session.started_at, session.ended_at)
                header["timer"].set_value(_format_clock(elapsed))
                header["timer"].caption.setText("当前阶段用时" if active else "本次测试时长")
                header["infos"]["已记录采样"].set_value(f"{len(session.samples)} 条")
                index = session.current_stage_index
                if index < len(session.stage_names):
                    if active:
                        word = "进行中" if session.stage_active else "待开始"
                        header["infos"]["当前阶段"].set_value(f"{index + 1}/{len(session.stage_names)} {session.stage_names[index]} · {word}")
                    else:
                        header["infos"]["当前阶段"].set_value(f"已完成 {len(session.stage_results)}/{len(session.stage_names)} 阶段")
                else:
                    header["infos"]["当前阶段"].set_value(f"已全部完成（{len(session.stage_names)} 阶段）")
            else:
                header["timer"].set_value("00:00:00")
                header["timer"].caption.setText("当前阶段用时")
                header["infos"]["已记录采样"].set_value("—")
                header["infos"]["当前阶段"].set_value("—")
            stage_running = bool(active and session is not None and session.stage_active)
            status_text = "采集中" if stage_running else ("阶段暂停" if active else "待机")
            status_tone = "green" if stage_running else ("amber" if active else "muted")
            header["status"].set_value(status_text)
            set_property(header["status"].value, "tone", status_tone)

        header = headers.get("charging")
        if header:
            session = self.charge_session
            active = bool(session and session.active)
            if session is not None:
                if active:
                    elapsed = self._current_elapsed()
                else:
                    elapsed = _elapsed_between(session.started_at, session.ended_at)
                header["timer"].set_value(_format_clock(elapsed))
                header["timer"].caption.setText("本次充电时长" if active and session.active_event is not None else "本次记录时长")
                header["infos"]["已记录采样"].set_value(f"{len(session.samples)} 条")
                event_count = len(session.events) + (1 if session.active_event is not None else 0)
                header["infos"]["充电事件"].set_value(f"{event_count} 次")
            else:
                header["timer"].set_value("00:00:00")
                header["timer"].caption.setText("本次充电时长")
                header["infos"]["已记录采样"].set_value("—")
                header["infos"]["充电事件"].set_value("—")
            header["status"].set_value("记录中" if active else "待机")
            set_property(header["status"].value, "tone", "green" if active else "muted")

    def _stat_row(self, cards: list) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(10)
        for card in cards:
            card.setParent(None)
            row.addWidget(card, 1)
        return row

    def _plot_panel(
        self,
        icon_name: str,
        title: str,
        subtitle: str,
        metric_combo: QComboBox,
        pen_label: str,
        pen_color: str,
        y_text: str,
        x_text: str,
    ) -> tuple[QFrame, QComboBox, pg.PlotWidget, QLabel, QLabel]:
        card, layout = card_frame()
        layout.setContentsMargins(14, 11, 14, 10)
        header = QHBoxLayout()
        header.setSpacing(6)
        header.addWidget(icon_label(icon_name, "@accent", 14))
        header.addWidget(accent_title(title))
        header.addSpacing(4)
        sub = QLabel(subtitle)
        sub.setObjectName("cardSub")
        sub.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        sub.setMinimumWidth(0)
        header.addWidget(sub, 1)
        reset_button = QPushButton("恢复默认比例")
        reset_button.setObjectName("plotResetButton")
        reset_button.setIcon(icon("refresh", "#4A566B", 11))
        reset_button.setCursor(Qt.PointingHandCursor)
        reset_button.setToolTip("恢复纵轴随数据自动调整、横轴显示全部数据；手动缩放或拖动后会暂停自动调整")
        header.addWidget(reset_button)
        metric_combo.setFixedWidth(118)
        header.addWidget(metric_combo)
        layout.addLayout(header)

        plot = pg.PlotWidget(background=current_palette().surface)
        _style_chart(plot, y_text, x_text)
        plot.setMinimumHeight(170)
        plot.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        plot.setMouseEnabled(x=True, y=False)
        plot.getAxis("bottom").enableAutoSIPrefix(False)
        plot.getPlotItem().vb.sigRangeChangedManually.connect(lambda _mask, w=plot: self._on_plot_manual_range(w))
        layout.addWidget(plot, 1)

        footer = QHBoxLayout()
        footer.setSpacing(6)
        footer.setContentsMargins(2, 2, 2, 0)
        dash = legend_dash(pen_color, 16)
        footer.addWidget(dash)
        legend_first = QLabel(pen_label)
        legend_first.setObjectName("legendText")
        footer.addWidget(legend_first)
        footer.addStretch(1)
        points_label = QLabel("共 0 点")
        points_label.setObjectName("legendText")
        footer.addWidget(points_label)
        state_label = QLabel()
        style_pill(state_label, "muted", "STANDBY")
        footer.addWidget(state_label)
        layout.addLayout(footer)
        if not hasattr(self, "_plot_legend_widgets"):
            self._plot_legend_widgets = {}
        self._plot_legend_widgets[plot] = (legend_first, dash)
        if "plot_legend_dash" not in self.__dict__:
            self.plot_legend_label = legend_first
            self.plot_legend_dash = dash
        if not hasattr(self, "_plot_reset_buttons"):
            self._plot_reset_buttons = {}
        if not hasattr(self, "_plot_manual_range"):
            self._plot_manual_range = {}
        self._plot_reset_buttons[plot] = reset_button
        self._plot_manual_range[plot] = False
        set_property(reset_button, "manual", False)
        reset_button.clicked.connect(lambda _checked=False, w=plot: self._reset_plot_range(w))
        return card, metric_combo, plot, points_label, state_label

    def _table_panel(self, title: str, subtitle: str, headers: list[str]) -> tuple[QFrame, QTableWidget]:
        card, layout = card_frame()
        layout.setContentsMargins(14, 11, 14, 12)
        self._card_heading(layout, "terminal", title, subtitle)
        table = QTableWidget(0, len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        table.horizontalHeader().setHighlightSections(False)
        table.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        table.verticalHeader().setVisible(False)
        table.verticalHeader().setDefaultSectionSize(28)
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.setSelectionBehavior(QTableWidget.SelectRows)
        table.setShowGrid(False)
        table.setWordWrap(False)
        table.setMinimumHeight(112)
        table.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        wrap = QFrame()
        wrap.setObjectName("tableWrap")
        wrap_layout = QVBoxLayout(wrap)
        wrap_layout.setContentsMargins(1, 1, 1, 1)
        wrap_layout.addWidget(table)
        layout.addWidget(wrap, 1)
        return card, table

    def _setup_page(self, key: str, scope: str, info: list[tuple[str, str]]) -> tuple[QScrollArea, QVBoxLayout]:
        """创建页面滚动容器与该页顶栏，返回 (滚动区域, 内容布局)。

        `key` 用于区分耗电记录("discharge")与充电记录("charging")两页各自的顶栏控件。
        """
        scroll, _content, layout = self._center_container()
        header = self._header_bar((key, scope), info)
        layout.addWidget(header)
        return scroll, layout

    def _state_scope(self) -> str:
        return "charge" if self.mode_tabs.currentIndex() == 1 else "discharge"

    def _build_discharge_page(self) -> None:
        """耗电记录页：左侧连接与预设，中间监测总览，右侧日志。"""
        scroll, layout = self._setup_page(
            "discharge",
            "耗电测试",
            [("已记录采样", "—"), ("当前阶段", "—")],
        )

        self.level_card = StatCard("当前电量", "%", "等待采集")
        self.voltage_card = StatCard("电压", "V", "等待采集")
        self.temperature_card = StatCard("温度", "°C", "等待采集")
        self.charge_card = StatCard("状态", "", "等待采集")
        self.level_value = self.level_card.value_label
        self.voltage_value = self.voltage_card.value_label
        self.temperature_value = self.temperature_card.value_label
        self.charge_value = self.charge_card.value_label
        layout.addLayout(self._stat_row([
            self.level_card,
            self.voltage_card,
            self.temperature_card,
            self.charge_card,
        ]))

        self.metric_combo = QComboBox()
        self.metric_combo.addItems(["电量 (%)", "电压 (V)", "温度 (°C)"])
        self.metric_combo.currentIndexChanged.connect(self.refresh_plot)
        card, _combo, self.plot_widget, self.points_label, self.plot_state_label = self._plot_panel(
            "sliders",
            "实时曲线",
            "REAL-TIME BATTERY TELEMETRY",
            self.metric_combo,
            "电量 (%)",
            current_palette().accent,
            "电量 (%)",
            "总经过时间 (s)",
        )
        self.curve = self.plot_widget.plot([], [], pen=pg.mkPen(current_palette().accent, width=2.2), connect="finite")
        self.curve.setDownsampling(auto=True, method="peak")
        self.plot_reset_button = self._plot_reset_buttons[self.plot_widget]
        layout.addWidget(card, 1)

        table_card, self.stage_table = self._table_panel(
            "阶段汇总",
            "STAGE SUMMARY",
            ["阶段", "测试项目", "开始电量", "结束电量", "消耗电量", "状态"],
        )
        layout.addWidget(table_card, 1)

        control, control_layout = card_frame()
        self._card_heading(control_layout, "info", "阶段控制", "STAGE CONTROL")
        control_row = QHBoxLayout()
        control_row.setSpacing(6)
        self._discharge_end_stage_button = QPushButton("结束本阶段")
        self._discharge_end_stage_button.setObjectName("ghostButton")
        self._discharge_end_stage_button.setIcon(icon("flag", "#4A566B", 13))
        self._discharge_end_stage_button.setCursor(Qt.PointingHandCursor)
        self._discharge_end_stage_button.clicked.connect(self.end_current_stage)
        self._discharge_begin_stage_button = QPushButton("开始下一阶段")
        self._discharge_begin_stage_button.setObjectName("ghostButton")
        self._discharge_begin_stage_button.setIcon(icon("next", "#4A566B", 13))
        self._discharge_begin_stage_button.setCursor(Qt.PointingHandCursor)
        self._discharge_begin_stage_button.clicked.connect(self.start_next_stage)
        self._discharge_end_stage_button.setEnabled(False)
        self._discharge_begin_stage_button.setEnabled(False)
        hint = QLabel("阶段的提交顺序与左侧“测试控制”完全一致；顶部主操作按钮也会随阶段状态切换为“结束本阶段 / 开始下一阶段”。")
        hint.setObjectName("statusText")
        hint.setWordWrap(True)
        control_row.addWidget(self._discharge_end_stage_button)
        control_row.addWidget(self._discharge_begin_stage_button)
        control_row.addSpacing(6)
        control_row.addWidget(hint, 1)
        control_layout.addLayout(control_row)
        layout.addWidget(control)

        layout.addStretch(1)
        self.mode_stack.addWidget(scroll)

    def _build_charging_page(self) -> None:
        """充电记录页：与耗电记录采用同一套监测总览布局，控件彼此独立。"""
        scroll, layout = self._setup_page(
            "charging",
            "充电记录",
            [("已记录采样", "—"), ("充电事件", "—")],
        )

        self.charge_level_card = StatCard("当前电量", "%", "等待采集", tone="green")
        self.charge_voltage_card = StatCard("电压", "V", "等待采集")
        self.charge_temperature_card = StatCard("温度", "°C", "等待采集")
        self.charge_mode_card = StatCard("充电状态", "", "等待采集")
        self.charge_duration_card = StatCard("本次充电时长", "", "等待充电事件")
        self.charge_level_value = self.charge_level_card.value_label
        self.charge_voltage_value = self.charge_voltage_card.value_label
        self.charge_temperature_value = self.charge_temperature_card.value_label
        self.charge_mode_value = self.charge_mode_card.value_label
        self.charge_duration_value = self.charge_duration_card.value_label
        layout.addLayout(self._stat_row([
            self.charge_level_card,
            self.charge_voltage_card,
            self.charge_temperature_card,
            self.charge_mode_card,
            self.charge_duration_card,
        ]))

        self.charge_metric_combo = QComboBox()
        self.charge_metric_combo.addItems(["电量 (%)", "电压 (V)", "温度 (°C)"])
        self.charge_metric_combo.currentIndexChanged.connect(self.refresh_charge_plot)
        card, _combo, self.charge_plot_widget, self.charge_points_label, self.charge_plot_state_label = self._plot_panel(
            "sliders",
            "实时曲线",
            "REAL-TIME CHARGING TELEMETRY",
            self.charge_metric_combo,
            "电量 (%)",
            GREEN,
            "电量 (%)",
            "本次记录经过时间 (s)",
        )
        self.charge_curve = self.charge_plot_widget.plot([], [], pen=pg.mkPen(GREEN, width=2.2), connect="finite")
        self.charge_curve.setDownsampling(auto=True, method="peak")
        self.charge_plot_reset_button = self._plot_reset_buttons[self.charge_plot_widget]
        self.charge_plot_widget.setMinimumHeight(130)
        layout.addWidget(card, 1)

        speed_card = self._speed_plot_card()
        layout.addWidget(speed_card, 1)

        table_card, self.charge_table = self._table_panel(
            "充电汇总",
            "CHARGING SUMMARY",
            ["序号", "充电方式", "开始电量", "结束电量", "充入百分点", "状态"],
        )
        layout.addWidget(table_card, 1)

        control, control_layout = card_frame()
        self._card_heading(control_layout, "bolt", "充电记录说明", "CHARGING NOTES")
        hint = QLabel(
            "充电测试人、充电采样间隔与“继续记录 / 充电断开自动停止”开关在左侧“充电记录设置”中调整；"
            "充电记录与耗电记录各自拥有独立的左侧栏、开始/停止与导出按钮，互不影响。"
        )
        hint.setObjectName("statusText")
        hint.setWordWrap(True)
        control_layout.addWidget(hint)
        layout.addWidget(control)

        layout.addStretch(1)
        self.mode_stack.addWidget(scroll)

    def _on_charge_follow_toggled(self, _checked: bool) -> None:
        self.charge_refresh_resume_hint()
        self.save_settings()

    def _speed_plot_card(self) -> QFrame:
        card, layout = card_frame()
        layout.setContentsMargins(14, 11, 14, 10)
        header = QHBoxLayout()
        header.setSpacing(6)
        header.addWidget(icon_label("bolt", "@accent_alt", 14))
        header.addWidget(accent_title("充电速度曲线"))
        header.addSpacing(4)
        sub = QLabel("CHARGING SPEED · 每 5 分钟一个节点，与导出 Excel 同源")
        sub.setObjectName("cardSub")
        header.addWidget(sub)
        header.addStretch(1)
        legend = QLabel("电量 (%)")
        legend.setObjectName("legendText")
        header.addWidget(legend)
        layout.addLayout(header)
        plot = pg.PlotWidget(background=current_palette().surface)
        _style_chart(plot, "电量 (%)", "时间 (分钟)")
        plot.setMouseEnabled(x=False, y=False)
        plot.getAxis("bottom").enableAutoSIPrefix(False)
        plot.setYRange(0, 100, padding=0)
        plot.setMinimumHeight(170)
        plot.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        plot.getPlotItem().vb.sigRangeChangedManually.connect(lambda _mask, w=plot: self._on_plot_manual_range(w))
        layout.addWidget(plot, 1)
        self.charge_speed_plot_widget = plot
        self._plot_reset_buttons[plot] = None
        self._plot_manual_range[plot] = False
        speed_color = current_palette().chart_speed
        self.charge_speed_curve = plot.plot(
            [], [],
            pen=pg.mkPen(speed_color, width=2.5),
            symbol="o",
            symbolSize=6,
            symbolBrush=speed_color,
            symbolPen=pg.mkPen("#FFFFFF", width=1.2),
            connect="finite",
        )
        self.charge_speed_labels: list[pg.TextItem] = []
        return card

    def _apply_stylesheet(self) -> None:
        self.setStyleSheet(app_stylesheet(getattr(self, "_theme", None)))

    def set_theme(self, theme: str, *, persist: bool = True) -> str:
        app = QApplication.instance()
        target = normalize_theme(theme)
        if target != current_theme() or app is None or not app.styleSheet():
            apply_application_theme(app, target)
        normalized = current_theme()
        self._theme = normalized
        self.settings["theme"] = normalized
        self._sync_theme_combo()
        if persist and hasattr(self, "model_input"):
            self.save_settings()
        return normalized

    def _sync_theme_combo(self) -> None:
        combo = getattr(self, "theme_combo", None)
        if combo is None:
            return
        index = combo.findData(self._theme)
        if index >= 0 and combo.currentIndex() != index:
            combo.blockSignals(True)
            combo.setCurrentIndex(index)
            combo.blockSignals(False)

    def _on_theme_combo_changed(self, index: int) -> None:
        if index < 0:
            return
        theme = self.theme_combo.itemData(index)
        self.set_theme(theme if theme is not None else self.theme_combo.itemText(index), persist=True)

    def _on_global_theme_changed(self, theme: str) -> None:
        if getattr(self, "_closing", False):
            return
        normalized = normalize_theme(theme)
        self._theme = normalized
        if isinstance(getattr(self, "settings", None), dict):
            self.settings["theme"] = normalized
        self._apply_stylesheet()
        self._sync_theme_combo()
        self._refresh_theme_viewports()
        self._refresh_theme_charts()
        refresh_theme_widgets(QApplication.instance(), self)

    def _refresh_theme_viewports(self) -> None:
        color = QColor(current_palette().app_bg)
        for scroll in self.findChildren(QScrollArea, "centerScroll"):
            viewport = scroll.viewport()
            palette = viewport.palette()
            palette.setColor(QPalette.Base, color)
            palette.setColor(QPalette.Window, color)
            viewport.setPalette(palette)

    def _set_plot_legend(self, plot, text: str, color: str) -> None:
        widgets = getattr(self, "_plot_legend_widgets", {}).get(plot)
        if widgets is None:
            return
        legend_label, dash = widgets
        legend_label.setText(text)
        dash.setStyleSheet(f"background: {color}; border: none; border-radius: 1px;")

    def _refresh_theme_charts(self) -> None:
        if not hasattr(self, "plot_widget"):
            return
        palette = current_palette()
        for plot in (self.plot_widget, self.charge_plot_widget, self.charge_speed_plot_widget):
            _style_chart(plot)
        self.refresh_plot()
        self.charge_curve.setPen(pg.mkPen(GREEN, width=2.2))
        self._set_plot_legend(self.charge_plot_widget, "电量 (%)", GREEN)
        speed_color = palette.chart_speed
        self.charge_speed_curve.setPen(pg.mkPen(speed_color, width=2.5))
        self.charge_speed_curve.setSymbolBrush(QColor(speed_color))
        self.charge_speed_curve.setSymbolPen(pg.mkPen(palette.surface, width=1.2))
        self.refresh_charge_speed_curve()

    def _on_mode_changed(self, index: int) -> None:
        if not hasattr(self, "mode_stack"):
            return
        self.mode_stack.setCurrentIndex(index)
        if hasattr(self, "side_stack"):
            self.side_stack.setCurrentIndex(index)
        self.log_stack.setCurrentIndex(index)
        self.log_output = self.charge_log_output if index == 1 else self.discharge_log_output
        self._sync_state_controls()
        self.save_settings()

    @property
    def active_mode(self) -> str:
        return "charging" if hasattr(self, "mode_tabs") and self.mode_tabs.currentIndex() == 1 else "discharge"

    @property
    def mode_busy(self) -> bool:
        """耗电测试与充电记录互斥：任一页签正在采集时冻结另一个页签的开始操作。"""
        discharging = bool(self.session and self.session.active)
        charging = bool(self.charge_session and self.charge_session.active)
        return discharging or charging

    def _refresh_mode_locks(self) -> None:
        discharging = bool(self.session and self.session.active)
        charging = bool(self.charge_session and self.charge_session.active)
        exporting = bool(self.exporting or self.charge_exporting)
        self.start_button.setEnabled(not (discharging or charging or exporting))
        self.charge_start_button.setEnabled(not (discharging or charging or exporting))
        if hasattr(self, "template_settings_button"):
            self.template_settings_button.setEnabled(not (discharging or self.exporting))
            self._sync_template_menu_actions()
        if hasattr(self, "mode_stack"):
            self._sync_state_controls()

    def _setup_tray_icon(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        tray = QSystemTrayIcon(QIcon(str(resource_path("assets", "icons", "app.png"))), self)
        tray.setToolTip("ADB 电量记录仪")
        menu = QMenu()
        show_action = menu.addAction("显示主窗口")
        show_action.triggered.connect(self._restore_window)
        menu.addSeparator()
        quit_action = menu.addAction("退出")
        quit_action.triggered.connect(self.close)
        tray.setContextMenu(menu)
        tray.activated.connect(self._on_tray_activated)
        tray.show()
        self.tray_icon = tray

    def _on_tray_activated(self, reason) -> None:
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self._restore_window()

    def _restore_window(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _stat_card(self, layout: QGridLayout, column: int, title: str, value: str) -> QLabel:
        frame = QFrame()
        frame.setObjectName("statCard")
        frame_layout = QVBoxLayout(frame)
        frame_layout.addWidget(QLabel(title))
        value_label = QLabel(value)
        value_label.setObjectName("statValue")
        frame_layout.addWidget(value_label)
        layout.addWidget(frame, 0, column)
        layout.setColumnStretch(column, 1)
        return value_label

    def _reload_templates(self, selected_id: str | None = None, fallback_index: int = 0) -> None:
        selected_id = selected_id or self.test_type_combo.currentData()
        self.test_type_combo.clear()
        for template in self.template_manager.list_templates():
            label = template.display_name
            self.test_type_combo.addItem(label, template.template_id)
        index = self.test_type_combo.findData(selected_id)
        if index < 0:
            count = self.test_type_combo.count()
            index = min(max(fallback_index, 0), count - 1) if count else -1
        self.test_type_combo.setCurrentIndex(index)
        self._update_template_plan()

    def _update_template_plan(self, *_args) -> None:
        template_id = self.test_type_combo.currentData()
        if not template_id:
            if self.template_manager.has_hidden_builtins():
                self.template_settings_button.setToolTip(
                    "当前没有可用模板\n可通过“导入新模板”或“恢复内置模板”添加"
                )
            else:
                self.template_settings_button.setToolTip("当前没有可用模板，可通过“导入新模板”添加")
            self._sync_template_menu_actions()
            return
        try:
            template = self.template_manager.get(template_id)
        except KeyError:
            self.template_settings_button.setToolTip("当前模板不可用")
            self._sync_template_menu_actions()
            return
        durations = "、".join(
            f"{index + 1}. {name}：{format_duration(minutes)}"
            for index, (name, minutes) in enumerate(zip(template.stage_names, template.stage_durations_minutes))
        )
        self.template_settings_button.setToolTip(f"{template.display_name}\n{durations}")
        self._sync_template_menu_actions()

    def _sync_template_menu_actions(self) -> None:
        if not hasattr(self, "template_menu"):
            return
        busy = bool((self.session and self.session.active) or self.exporting)
        try:
            template = self._selected_template()
        except (KeyError, ValueError):
            template = None
        has_template = template is not None
        self.download_template_action.setEnabled(has_template and not busy)
        self.edit_template_action.setEnabled(has_template and not busy)
        self.delete_template_action.setEnabled(has_template and not busy)
        self.import_template_action.setEnabled(not busy)
        self.restore_builtin_action.setEnabled(
            self.template_manager.has_hidden_builtins() and not busy
        )
        if template is None:
            self.delete_template_action.setToolTip("请先选择要删除的测试模板")
        elif template.built_in:
            self.delete_template_action.setToolTip(
                f"从列表移除内置模板“{template.display_name}”（可通过“恢复内置模板”找回）"
            )
        else:
            self.delete_template_action.setToolTip(
                f"删除自定义模板“{template.display_name}”及其本地副本"
            )

    def _selected_template(self):
        template_id = self.test_type_combo.currentData()
        if not template_id:
            raise ValueError("没有可用的测试模板。")
        return self.template_manager.get(template_id)

    def download_current_template(self) -> None:
        try:
            template = self._selected_template()
        except (KeyError, ValueError) as exc:
            QMessageBox.warning(self, "无法下载模板", str(exc))
            return
        default_path = exports_root() / f"{template.display_name}_空白模板.xlsx"
        filename, _ = QFileDialog.getSaveFileName(
            self, "下载当前模板", str(default_path), "Excel 模板 (*.xlsx)"
        )
        if not filename:
            return
        try:
            path = self.template_manager.download_template(template, filename)
        except (OSError, ValueError) as exc:
            QMessageBox.critical(self, "模板下载失败", str(exc))
            return
        self.log(f"模板已下载：{path}")
        QMessageBox.information(self, "下载完成", f"空白模板已保存：\n{path}")

    def import_template(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(
            self, "导入新的测试模板", "", "Excel 模板 (*.xlsx)"
        )
        if not filename:
            return
        if self.session and self.session.active:
            QMessageBox.information(self, "测试进行中", "测试期间不能导入或编辑模板。")
            return
        source = Path(filename)
        try:
            _test_type, stage_names = self.template_manager.inspect_template(source)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "模板导入失败", str(exc))
            return
        dialog = TemplateSettingsDialog(stage_names, title="导入新模板", source_name=source.stem, parent=self)
        if dialog.exec() != QDialog.Accepted:
            return
        settings = dialog.result_data
        try:
            template = self.template_manager.import_template(filename, **settings)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "模板导入失败", str(exc))
            return
        self._reload_templates(template.template_id)
        self.save_settings()
        self.log(f"已导入模板“{template.display_name}”，识别到 {len(template.stage_names)} 个阶段。")
        QMessageBox.information(
            self,
            "导入成功",
            f"已导入“{template.display_name}”。\n识别到 {len(template.stage_names)} 个测试阶段，原文件保持不变。",
        )

    def edit_current_template(self) -> None:
        try:
            template = self._selected_template()
        except (KeyError, ValueError) as exc:
            QMessageBox.warning(self, "无法编辑模板", str(exc))
            return
        if self.session and self.session.active:
            QMessageBox.information(self, "测试进行中", "测试期间不能导入或编辑模板。")
            return
        dialog = TemplateSettingsDialog(list(template.stage_names), title="编辑模板", template=template, parent=self)
        if dialog.exec() != QDialog.Accepted:
            return
        try:
            updated = self.template_manager.update_template(template.template_id, **dialog.result_data)
        except (OSError, ValueError, KeyError) as exc:
            QMessageBox.warning(self, "模板保存失败", str(exc))
            return
        self._reload_templates(updated.template_id)
        self.save_settings()
        self.log(f"模板设置已保存：“{updated.display_name}”。")

    def delete_current_template(self) -> None:
        try:
            template = self._selected_template()
        except (KeyError, ValueError) as exc:
            QMessageBox.warning(self, "无法删除模板", str(exc))
            return
        if self.session and self.session.active:
            QMessageBox.information(self, "测试进行中", "测试期间不能删除模板。")
            return
        if self.exporting:
            QMessageBox.information(self, "正在导出", "导出进行中不能删除模板，请稍候。")
            return

        if template.built_in:
            message = (
                f"确定删除内置模板“{template.display_name}”吗？\n\n"
                "该模板将从下拉列表中移除，软件自带的原始文件会保留；"
                "之后可通过“模板设置菜单 → 恢复内置模板”重新显示。"
            )
        else:
            message = (
                f"确定删除模板“{template.display_name}”吗？\n\n"
                "软件中保存的模板副本和设置将被删除，你原来选择的文件不受影响，删除后不可恢复。"
            )
        if self.test_type_combo.count() == 1:
            message += "\n\n这是当前最后一个测试模板，删除后需要重新导入模板"
            message += "或恢复内置模板才能开始新测试。" if (
                template.built_in or self.template_manager.has_hidden_builtins()
            ) else "才能开始新测试。"
        answer = QMessageBox.question(
            self,
            "删除模板",
            message,
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return

        deleted_index = self.test_type_combo.currentIndex()
        session = self.session
        snapshot_created = False
        if (
            not template.built_in
            and session is not None
            and not session.active
            and session.template_path
            and Path(session.template_path).resolve() == template.path.resolve()
        ):
            snapshot_path = session.directory / "template_snapshot.xlsx"
            try:
                self.template_manager.download_template(template, snapshot_path)
                session.rebind_template(snapshot_path)
                snapshot_created = True
            except OSError as exc:
                QMessageBox.critical(
                    self, "模板删除失败", f"无法为当前测试结果备份模板，已取消删除：\n{exc}"
                )
                return

        try:
            deleted = self.template_manager.delete_template(template.template_id)
        except (OSError, KeyError) as exc:
            detail = exc.args[0] if exc.args else "找不到所选测试模板。"
            QMessageBox.warning(self, "模板删除失败", str(detail))
            return

        self._reload_templates(deleted.template_id, fallback_index=deleted_index)
        self.save_settings()
        if deleted.built_in:
            self.log(f"内置模板“{deleted.display_name}”已从列表删除，可通过“恢复内置模板”找回。")
        else:
            suffix = "，当前测试结果使用的模板已备份到会话目录，仍可正常导出 Excel。" if snapshot_created else "。"
            self.log(f"已删除模板“{deleted.display_name}”及其本地副本{suffix}")

    def restore_builtin_templates(self) -> None:
        if self.session and self.session.active:
            QMessageBox.information(self, "测试进行中", "测试期间不能恢复内置模板。")
            return
        if self.exporting:
            QMessageBox.information(self, "正在导出", "导出进行中不能恢复内置模板，请稍候。")
            return
        current_id = self.test_type_combo.currentData()
        current_index = self.test_type_combo.currentIndex()
        try:
            restored = self.template_manager.restore_builtin_templates()
        except OSError as exc:
            QMessageBox.warning(self, "恢复内置模板失败", str(exc))
            return
        self._reload_templates(current_id, fallback_index=max(current_index, 0))
        self.save_settings()
        self.log(f"已恢复 {restored} 个内置模板。" if restored else "没有需要恢复的内置模板。")

    def _load_settings(self) -> None:
        theme = normalize_theme(self.settings.get("theme", DEFAULT_THEME))
        self._theme = theme
        self.settings["theme"] = theme
        if current_theme() != theme:
            apply_application_theme(QApplication.instance(), theme)
        self._sync_theme_combo()
        address = self.settings.get("connection_address", "")
        self.address_input.setText(address)
        self.charge_address_input.setText(address)
        self.model_input.setText(self.settings.get("device_model", ""))
        self.tester_input.setText(self.settings.get("tester", ""))
        index = self.test_type_combo.findData(self.settings.get("template_id", ""))
        if index < 0:
            index = self.test_type_combo.findText(self.settings.get("test_type", ""))
        if index >= 0:
            self.test_type_combo.setCurrentIndex(index)
        interval = self.settings.get("sample_interval", 1)
        index = self.interval_combo.findData(interval)
        if index >= 0:
            self.interval_combo.setCurrentIndex(index)
        self.charge_tester_input.setText(self.settings.get("charging_tester", self.settings.get("tester", "")))
        charge_interval = self.settings.get("charge_sample_interval", 2)
        index = self.charge_interval_combo.findData(charge_interval)
        if index >= 0:
            self.charge_interval_combo.setCurrentIndex(index)
        self.charge_follow_checkbox.setChecked(bool(self.settings.get("charge_follow_up", True)))
        self.charge_auto_stop_checkbox.setChecked(bool(self.settings.get("charge_auto_stop", True)))
        mode = 1 if self.settings.get("active_mode") == "charging" else 0
        if self.mode_tabs.currentIndex() != mode:
            self.mode_tabs.setCurrentIndex(mode)
        self.mode_stack.setCurrentIndex(mode)

    def save_settings(self) -> None:
        self.settings_store.save({
            "device_model": self.model_input.text().strip(),
            "tester": self.tester_input.text().strip(),
            "connection_address": self.address_input.text().strip(),
            "test_type": self.test_type_combo.currentText(),
            "template_id": self.test_type_combo.currentData(),
            "sample_interval": self.interval_combo.currentData(),
            "charging_tester": self.charge_tester_input.text().strip(),
            "charge_sample_interval": self.charge_interval_combo.currentData(),
            "charge_follow_up": self.charge_follow_checkbox.isChecked(),
            "charge_auto_stop": self.charge_auto_stop_checkbox.isChecked(),
            "active_mode": self.active_mode,
            "theme": normalize_theme(self._theme),
        })

    def log(self, message: str) -> None:
        self.discharge_log_output.append_log(f"[{now_cn():%H:%M:%S}] {message}")

    def charge_log(self, message: str) -> None:
        self.charge_log_output.append_log(f"[{now_cn():%H:%M:%S}] {message}")

    def _require_adb(self) -> bool:
        if self.adb_path:
            return True
        QMessageBox.critical(self, "缺少 ADB", "未找到 ADB 组件，请重新安装或检查软件目录。")
        return False

    def _on_address_edited(self, charging: bool) -> None:
        """两个侧栏的地址框各自独立可编辑，但同步为同一个无线 ADB 连接地址。"""
        source = self.charge_address_input if charging else self.address_input
        text = source.text()
        if charging:
            self.address_input.setText(text)
        else:
            self.charge_address_input.setText(text)
        self.save_settings()

    def _link_views(self, charging: bool):
        """当前操作所属侧栏的连接控件组。"""
        address_input, connect_button, refresh_port_button, status, device_card = self._side_link_widgets(charging)
        return address_input, connect_button, refresh_port_button, status, device_card

    def _set_link_views(self, address: str, state: str, badge: str, name: str, sub: str, status_text: str, tone: str) -> None:
        """同步两个侧栏的连接状态、设备卡片与地址框：连接属于共享的无线 ADB，两侧显示保持一致。"""
        for charging in (False, True):
            address_input, connect_button, _refresh, status, device_card = self._link_views(charging)
            address_input.setText(address)
            connect_button.setEnabled(True)
            status.setText(status_text)
            set_property(status, "tone", tone)
            device_card.set_state(state, badge)
            device_card.name_label.setText(name)
            device_card.sub_label.setText(sub)

    def open_pairing(self, charging: bool = False) -> None:
        if not self._require_adb():
            return
        address_input = self.charge_address_input if charging else self.address_input
        dialog = PairingDialog(self.adb_path, self)
        dialog.connection_address.setText(address_input.text())
        dialog.connected.connect(self._on_connected)
        dialog.exec()

    def _launch_action_worker(self, action, *, on_success=None, on_failed=None, on_raw=None) -> ADBActionWorker:
        worker = ADBActionWorker(action, self)
        self._action_workers.add(worker)
        if on_success is not None:
            worker.succeeded.connect(on_success)
        if on_failed is not None:
            worker.failed.connect(on_failed)
        if on_raw is not None:
            worker.raw_failed.connect(on_raw)
        worker.finished.connect(lambda w=worker: self._action_workers.discard(w))
        worker.finished.connect(worker.deleteLater)
        worker.start()
        return worker

    def _stop_battery_worker(self, worker) -> None:
        if worker is None:
            return
        worker.stop()
        worker.wait(5000)
        is_running = getattr(worker, "isRunning", None)
        if callable(is_running) and is_running():
            detach = getattr(worker, "setParent", None)
            if callable(detach):
                detach(None)
            _track_detached_thread(worker)

    def connect_phone(self, charging: bool = False) -> None:
        if not self._require_adb():
            return
        address_input, connect_button, refresh_port_button, status, device_card = self._link_views(charging)
        address = address_input.text().strip()
        client = ADBClient(self.adb_path)

        def connect_and_read_model():
            output = client.connect(address)
            try:
                model = client.device_model(address)
            except Exception:
                model = ""
            return address, model, output

        connect_button.setEnabled(False)
        refresh_port_button.setEnabled(False)
        status.setText("正在连接手机……")
        device_card.set_state("linking", "LINKING")
        device_card.name_label.setText("正在连接")
        device_card.sub_label.setText(address or "等待连接地址")
        set_property(status, "tone", "linking")
        self._launch_action_worker(
            connect_and_read_model,
            on_success=self._on_action_connected,
            on_failed=lambda message, raw="": self._on_connection_failed(message, raw, charging),
            on_raw=self._on_connection_raw_failed,
        )

    def _on_connection_raw_failed(self, raw: str) -> None:
        if raw:
            self.log(f"ADB 原始返回：{raw}")

    def refresh_wireless_port(self, charging: bool = False) -> None:
        if not self._require_adb():
            return
        address_input, connect_button, refresh_port_button, status, device_card = self._link_views(charging)
        address = address_input.text().strip()
        client = ADBClient(self.adb_path)
        connect_button.setEnabled(False)
        refresh_port_button.setEnabled(False)
        status.setText("正在刷新无线调试端口……")
        device_card.set_state("linking", "LINKING")
        device_card.name_label.setText("正在刷新端口")
        device_card.sub_label.setText(address or "等待连接地址")
        set_property(status, "tone", "linking")

        def refresh_and_read_model():
            new_address, output = client.refresh_wireless_address(address)
            try:
                model = client.device_model(new_address)
            except Exception:
                model = ""
            return new_address, model, output

        self._launch_action_worker(
            refresh_and_read_model,
            on_success=self._on_port_refreshed,
            on_failed=lambda message, raw="": self._on_connection_failed(message, raw, charging),
            on_raw=self._on_connection_raw_failed,
        )

    def _on_port_refreshed(self, result) -> None:
        if self._closing:
            return
        new_address, model, _output = result
        self._on_connected(new_address, model)
        self.log(f"无线调试端口已刷新：{new_address}")

    def _on_action_connected(self, result) -> None:
        if self._closing:
            return
        address, model, output = result
        self._on_connected(address, model)
        self.log(output)

    def _on_connected(self, address: str, model: str) -> None:
        self.serial = address
        if model:
            self.model_input.setText(model)
        status_text = f"已连接：{address}\n设备：{model or '型号未读取'}"
        self._set_link_views(
            address,
            "ready",
            "READY",
            model or "已连接设备",
            address,
            status_text,
            "ready",
        )
        self._refresh_header_context()
        self.charge_refresh_resume_hint()
        self.log(f"手机连接成功：{address}（{model or '型号未知'}）")
        self.save_settings()

    def _on_connection_failed(self, message: str, raw: str = "", charging: bool = False) -> None:
        if self._closing:
            return
        for side in (False, True):
            _address, connect_button, refresh_port_button, status, device_card = self._link_views(side)
            connect_button.setEnabled(True)
            refresh_port_button.setEnabled(True)
            status.setText("连接失败")
            set_property(status, "tone", "error")
            device_card.set_state("error", "ERROR")
            device_card.sub_label.setText("连接失败，请重试")
        self.log(f"连接失败：{message}")
        if raw:
            self.log(f"ADB 原始返回：{raw}")
        QMessageBox.warning(self, "连接失败", message)

    def start_test(self) -> None:
        if not self._require_adb():
            return
        if not self.serial:
            QMessageBox.warning(self, "尚未连接", "请先连接手机，再开始测试。")
            return
        if self.session and self.session.active:
            QMessageBox.information(self, "测试进行中", "当前已有测试正在进行。")
            return
        if self.charge_session and self.charge_session.active:
            QMessageBox.information(self, "充电记录进行中", "充电记录正在进行，请先停止充电记录，再开始耗电测试。")
            return
        if not self.model_input.text().strip():
            QMessageBox.warning(self, "缺少设备型号", "请填写设备型号。")
            return

        try:
            config = self._selected_template()
        except (KeyError, ValueError) as exc:
            QMessageBox.warning(self, "模板不可用", str(exc))
            return
        test_type = config.test_type
        try:
            self.session = RecordingSession(
                device_model=self.model_input.text(),
                tester=self.tester_input.text(),
                test_type=test_type,
                stage_names=list(config.stage_names),
                template_name=config.template_name,
                template_path=config.path,
                template_display_name=config.display_name,
                stage_durations_minutes=config.stage_durations_minutes,
                export_options=config.export_options,
            )
        except OSError as exc:
            QMessageBox.critical(self, "无法创建备份", str(exc))
            return

        self.sample_history = []
        self.read_error_count = 0
        self._reminded_stage = None
        self.curve.setData([], [])
        self._update_plot_footer(self.points_label, self.plot_state_label, 0, True)
        self._prepare_stage_table()
        self.worker = BatteryWorker(self.adb_path, self.serial, self.interval_combo.currentData(), self)
        self.worker.reading_ready.connect(self.on_reading)
        self.worker.error_occurred.connect(self.on_read_error)
        self.worker.recovered.connect(self.on_read_recovered)
        self.worker.start()
        self.start_button.setEnabled(False)
        self.charge_start_button.setEnabled(False)
        self.end_stage_button.setEnabled(True)
        self.begin_stage_button.setEnabled(False)
        self.stop_button.setEnabled(True)
        self.export_button.setEnabled(False)
        self.test_type_combo.setEnabled(False)
        self.template_settings_button.setEnabled(False)
        self._sync_template_menu_actions()
        self.interval_combo.setEnabled(False)
        self.connection_status.setText(f"正在采集：{self.serial}")
        self.backup_status.setText(_soft_wrap_path(f"自动备份：{self.session.directory}"))
        self.backup_status.setToolTip(str(self.session.directory))
        self.log(f"开始 {config.display_name}，采样间隔 {self.interval_combo.currentData()} 秒，当前阶段：{self.session.current_stage_name}（计划 {format_duration(self.session.stage_durations_minutes[0])}）。")
        self._tick()
        self.save_settings()

    def _prepare_stage_table(self) -> None:
        names = self.session.stage_names
        self.stage_table.setRowCount(len(names))
        for index, name in enumerate(names):
            values = [str(index + 1), name, "—", "—", "—", "进行中" if index == 0 else "未开始"]
            for column, value in enumerate(values):
                self.stage_table.setItem(index, column, QTableWidgetItem(value))

    def on_reading(self, reading) -> None:
        if not self.session or not self.session.active:
            return
        if not self.session.stage_active:
            return
        try:
            sample = self.session.add_reading(reading)
        except Exception as exc:
            self.log(f"采样备份失败：{exc}")
            return
        if sample is None:
            return
        self.sample_history.append(sample)
        fraction = reading.battery_fraction
        index = len(self.sample_history)
        level_text = f"{fraction * 100:.0f}" if fraction is not None else "—"
        self.level_card.set_value(level_text, f"{reading.status} · 第 {index} 次采样", tone="green" if reading.status == "充电中" else "accent")
        self.voltage_card.set_value(
            f"{reading.voltage_mv / 1000:.3f}" if reading.voltage_mv is not None else "—",
            f"最新读数 · {now_cn():%H:%M:%S}",
        )
        self.temperature_card.set_value(
            f"{reading.temperature_c:.1f}" if reading.temperature_c is not None else "—",
            "电池温度",
            tone="amber" if (reading.temperature_c is not None and reading.temperature_c >= 40) else None,
        )
        self.charge_card.set_value(
            "采集中",
            f"第 {len(self.session.stage_results) + 1} 阶段进行中",
            tone="green",
        )
        self.refresh_plot()
        self._refresh_header_context()

    def refresh_plot(self, reset_range: bool = False) -> None:
        if reset_range:
            self._resume_plot_auto_range(self.plot_widget)
        metric = self.metric_combo.currentIndex()
        color = current_palette().accent
        self.curve.setPen(pg.mkPen(color, width=2.2))
        legend = ("电量 (%)", "电压 (V)", "温度 (°C)")[metric] if metric in (0, 1, 2) else "电量 (%)"
        self._set_plot_legend(self.plot_widget, legend, color)
        if not self.sample_history:
            self.curve.setData([], [])
            self._update_plot_footer(self.points_label, self.plot_state_label, 0, False)
            return
        x = [sample["elapsed_seconds"] for sample in self.sample_history]
        if metric == 0:
            y = [
                sample["level"] / (sample.get("scale") or 100) * 100
                if sample.get("level") is not None else math.nan
                for sample in self.sample_history
            ]
            self.plot_widget.setLabel("left", "电量 (%)")
            self._set_auto_y_range(x, y, clamp=(0.0, 100.0), padding_ratio=0.06, min_span=4.0)
        elif metric == 1:
            y = [sample["voltage_mv"] / 1000 if sample.get("voltage_mv") is not None else math.nan for sample in self.sample_history]
            self.plot_widget.setLabel("left", "电压 (V)")
            self._set_auto_y_range(x, y, padding_ratio=0.12, min_span=0.05)
        else:
            y = [sample.get("temperature_c") if sample.get("temperature_c") is not None else math.nan for sample in self.sample_history]
            self.plot_widget.setLabel("left", "温度 (°C)")
            self._set_auto_y_range(x, y, padding_ratio=0.12, min_span=1.0)
        self.curve.setData(x, y)
        running = bool(self.session and self.session.active)
        self._update_plot_footer(self.points_label, self.plot_state_label, len(self.sample_history), running)

    def _update_plot_footer(self, points_label: QLabel, state_label: QLabel, count: int, running: bool) -> None:
        if hasattr(points_label, "setText"):
            points_label.setText(f"共 {count} 点")
        if hasattr(state_label, "setText"):
            set_pill(state_label, "LIVE" if running else "STANDBY", "accent" if running else "muted")

    def _set_auto_y_range(
        self,
        x: list[float],
        y: list[float],
        clamp: tuple[float, float] | None = None,
        padding_ratio: float = 0.1,
        min_span: float = 0.0,
    ) -> None:
        self._apply_plot_y_range(self.plot_widget, x, y, clamp, padding_ratio, min_span)

    def _apply_plot_y_range(
        self,
        plot_widget,
        x: list[float],
        y: list[float],
        clamp: tuple[float, float] | None = None,
        padding_ratio: float = 0.1,
        min_span: float = 0.0,
    ) -> None:
        if self._plot_manual_range.get(plot_widget):
            return
        valid = [(xv, yv) for xv, yv in zip(x, y) if math.isfinite(yv)]
        if not valid:
            return
        values = [yv for _, yv in valid]
        low, high = min(values), max(values)
        span = high - low
        if span < min_span:
            middle = (high + low) / 2
            low = middle - min_span / 2
            high = middle + min_span / 2
            span = high - low
        padding = max(span * padding_ratio, 0.01)
        low -= padding
        high += padding
        if clamp is not None:
            low = max(clamp[0], low)
            high = min(clamp[1], high)
            if high - low < min_span:
                if low == clamp[0]:
                    high = min(clamp[1], low + min_span)
                elif high == clamp[1]:
                    low = max(clamp[0], high - min_span)
        if high <= low:
            return
        plot_widget.setYRange(low, high, padding=0)

    def _on_plot_manual_range(self, plot: pg.PlotWidget) -> None:
        """用户拖动/滚轮/框选缩放后标记为手动比例，暂停随数据自动调整。"""
        if self._plot_manual_range.get(plot):
            return
        self._plot_manual_range[plot] = True
        button = self._plot_reset_buttons.get(plot)
        if button is not None:
            set_property(button, "manual", True)
        if plot is getattr(self, "plot_widget", None):
            self.log("实时曲线已手动调整比例，自动调整已暂停；点击“恢复默认比例”可恢复。")
        elif plot is getattr(self, "charge_plot_widget", None):
            self.charge_log("充电实时曲线已手动调整比例，自动调整已暂停；点击“恢复默认比例”可恢复。")

    def _resume_plot_auto_range(self, plot: pg.PlotWidget) -> None:
        """清除手动比例标记，并让横轴回到自动范围（纵轴由随后的刷新按数据重新设定）。"""
        self._plot_manual_range[plot] = False
        button = self._plot_reset_buttons.get(plot)
        if button is not None:
            set_property(button, "manual", False)
        view_box = plot.getPlotItem().vb
        view_box.enableAutoRange(axis="x", enable=True)
        view_box.updateAutoRange()

    def _reset_plot_range(self, plot: pg.PlotWidget) -> None:
        if plot is getattr(self, "charge_speed_plot_widget", None):
            self._plot_manual_range[plot] = False
            if self.charge_session:
                self.refresh_charge_speed_curve()
            else:
                self._clear_charge_speed_curve()
            return
        if plot is getattr(self, "plot_widget", None):
            self.refresh_plot(reset_range=True)
        elif plot is getattr(self, "charge_plot_widget", None):
            self.refresh_charge_plot(reset_range=True)
        else:
            self._resume_plot_auto_range(plot)
            plot.getPlotItem().vb.autoRange()

    def on_read_error(self, message: str) -> None:
        self.read_error_count += 1
        self.connection_status.setText("读取暂时失败，将在下个周期自动重试")
        if self.read_error_count == 1 or self.read_error_count % 10 == 0:
            self.log(message)

    def on_read_recovered(self) -> None:
        self.connection_status.setText(f"读取已恢复：{self.serial}")
        self.log("手机数据读取已恢复。")
        self.read_error_count = 0

    def _tick(self) -> None:
        self._refresh_header_context()
        if not self.session or not self.session.active:
            return
        if not self.session.stage_active:
            next_index = self.session.current_stage_index
            if next_index < len(self.session.stage_names):
                self.stage_status.setText(
                    f"阶段 {next_index}/{len(self.session.stage_names)} 已结束，暂未开始记录\n"
                    f"请切换手机应用后，点击“开始下一阶段”。\n"
                    f"下一阶段：{self.session.current_stage_name}"
                )
            return
        elapsed = self.session.stage_elapsed_seconds
        stage_index = self.session.current_stage_index
        planned_minutes = self.session.stage_durations_minutes[stage_index]
        planned_seconds = planned_minutes * 60
        minutes, seconds = divmod(int(elapsed), 60)
        hours, minutes = divmod(minutes, 60)
        plan_text = format_duration(planned_minutes)
        if elapsed >= planned_seconds:
            progress_text = f"已到计划时长 {plan_text}，请手动结束本阶段"
        else:
            remaining = int(planned_seconds - elapsed)
            rem_minutes, rem_seconds = divmod(remaining, 60)
            rem_hours, rem_minutes = divmod(rem_minutes, 60)
            progress_text = f"计划 {plan_text}，剩余约 {rem_hours:02d}:{rem_minutes:02d}:{rem_seconds:02d}"
        self.stage_status.setText(
            f"当前阶段 {stage_index + 1}/{len(self.session.stage_names)}："
            f"{self.session.current_stage_name}\n本阶段已进行 {hours:02d}:{minutes:02d}:{seconds:02d}（{progress_text}）"
        )
        if elapsed >= planned_seconds and self._reminded_stage != stage_index:
            self._reminded_stage = stage_index
            self._trigger_stage_reminder()

    def _trigger_stage_reminder(self) -> None:
        stage_name = self.session.current_stage_name
        duration_text = format_duration(self.session.stage_durations_minutes[self.session.current_stage_index])
        self.log(f"“{stage_name}”已到计划时长 {duration_text}，请手动结束本阶段。")
        self._show_alert(
            "阶段到时提醒",
            f"“{stage_name}”已到计划时长 {duration_text}。\n请确认手机测试已结束，再点击“结束本阶段”。",
        )

    def _flash_taskbar(self) -> None:
        flash_window_without_foreground(int(self.winId()))
        QApplication.alert(self, 3000)

    def _show_alert(self, title: str, message: str) -> None:
        if self._alert_dialog is not None:
            try:
                self._alert_dialog.close()
            except RuntimeError:
                pass
        QApplication.beep()
        self._flash_taskbar()
        if self.tray_icon is not None and self.tray_icon.supportsMessages():
            self.tray_icon.showMessage(title, message, QSystemTrayIcon.Information, 10000)
        box = QMessageBox(self)
        box.setWindowTitle(title)
        box.setIcon(QMessageBox.Information)
        box.setText(message)
        box.setStandardButtons(QMessageBox.Ok)
        box.setWindowModality(Qt.NonModal)
        box.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        box.setAttribute(Qt.WA_DeleteOnClose, True)
        self._alert_dialog = box
        box.show()
        box.raise_()
        box.activateWindow()

    def end_current_stage(self) -> None:
        if not self.session or not self.session.active:
            return
        try:
            result = self.session.end_stage(completed=True)
        except RuntimeError as exc:
            QMessageBox.warning(self, "无法结束阶段", str(exc))
            return
        self._fill_stage_result(result)
        consumed = result.get("consumed_percentage_points")
        end_level = result.get("end_level")
        detail = f"{result['stage_name']}"
        if consumed is not None:
            detail += f"，消耗 {consumed} 个百分点"
        if end_level is not None:
            detail += f"，结束电量 {end_level}%"
        self.log(f"阶段结束：{detail}。")
        if self.session.current_stage_index >= len(self.session.stage_names):
            self.log("全部测试阶段已完成。")
            self._finish_session()
            QApplication.beep()
            self._flash_taskbar()
            self.log("测试已完成，正在等待导出 Excel。请确认导出路径。")
            self._show_alert(
                "全部阶段已完成",
                "全部测试阶段已完成。\n请确认导出路径，导出 Excel 后可查看结果。",
            )
            self.export_excel()
        else:
            next_stage_index = self.session.current_stage_index
            next_stage_name = self.session.current_stage_name
            self.stage_table.item(next_stage_index, 5).setText("待开始")
            self._reminded_stage = None
            self.end_stage_button.setEnabled(False)
            self.begin_stage_button.setEnabled(True)
            if self.worker is not None:
                self.worker.set_paused(True)
            self._refresh_header_context()
            self.log(f"本阶段已结束，测试已暂停。请切换手机应用后，点击“开始下一阶段”继续记录：{next_stage_name}。")
            QApplication.beep()
            self._flash_taskbar()
            self._show_alert(
                "阶段结束",
                f"“{result['stage_name']}”已结束，测试已暂停。\n"
                f"请切换手机应用后，点击“开始下一阶段”继续记录。\n"
                f"下一阶段：{next_stage_name}",
            )

    def start_next_stage(self) -> None:
        if not self.session or not self.session.active or self.session.stage_active:
            return
        try:
            self.session.start_stage()
        except RuntimeError as exc:
            QMessageBox.warning(self, "无法开始下一阶段", str(exc))
            return
        if self.worker is not None:
            self.worker.set_paused(False)
        index = self.session.current_stage_index
        if 0 <= index < self.stage_table.rowCount():
            self.stage_table.item(index, 5).setText("进行中")
        self._reminded_stage = None
        self.end_stage_button.setEnabled(True)
        self.begin_stage_button.setEnabled(False)
        self.log(f"开始下一阶段：{self.session.current_stage_name}（第 {index + 1} 阶段）。")
        self._tick()


    def _fill_stage_result(self, result: dict) -> None:
        row = result["stage_index"]
        start = result.get("start_level")
        end = result.get("end_level")
        consumed = result.get("consumed_percentage_points")
        self.stage_table.item(row, 2).setText(f"{start}%" if start is not None else "—")
        self.stage_table.item(row, 3).setText(f"{end}%" if end is not None else "—")
        self.stage_table.item(row, 4).setText(f"{consumed} 个百分点" if consumed is not None else "—")
        self.stage_table.item(row, 5).setText("已完成" if result["completed"] else "提前结束")

    def stop_test(self) -> None:
        if not self.session or not self.session.active:
            return
        answer = QMessageBox.question(self, "停止测试", "确定提前停止测试吗？已采集数据会保留，可继续导出 Excel。")
        if answer == QMessageBox.Yes:
            self._finish_session()

    def _finish_session(self) -> None:
        if not self.session or not self.session.active:
            return
        if self.worker:
            self._stop_battery_worker(self.worker)
        current_result_count = len(self.session.stage_results)
        self.session.finish()
        for result in self.session.stage_results[current_result_count:]:
            self._fill_stage_result(result)
        self.start_button.setEnabled(True)
        self.end_stage_button.setEnabled(False)
        self.begin_stage_button.setEnabled(False)
        self.stop_button.setEnabled(False)
        self.export_button.setEnabled(bool(self.session.samples))
        self.test_type_combo.setEnabled(True)
        self.template_settings_button.setEnabled(True)
        self.interval_combo.setEnabled(True)
        self.stage_status.setText("测试已停止，数据备份已完成")
        self.connection_status.setText(f"已连接：{self.serial}（当前未采集）")
        self._refresh_mode_locks()
        self._sync_state_controls()
        self._update_plot_footer(self.points_label, self.plot_state_label, len(self.sample_history), False)
        self.charge_card.set_value("已停止", "本次测试已结束，可导出 Excel", tone="muted")
        self.log(f"测试停止，共保存 {len(self.session.samples)} 条有效采样。")

    def _on_exported(self, path) -> None:
        self.exporting = False
        if self._closing:
            return
        self.export_button.setEnabled(bool(self.session and self.session.samples))
        self.start_button.setEnabled(True)
        self._refresh_mode_locks()
        self.log(f"Excel 导出成功：{path}")
        QMessageBox.information(self, "导出完成", f"Excel 已生成：\n{path}")

    def _on_export_failed(self, message: str) -> None:
        self.exporting = False
        if self._closing:
            return
        self.export_button.setEnabled(bool(self.session and self.session.samples))
        self.start_button.setEnabled(True)
        self._refresh_mode_locks()
        self.log(f"Excel 导出失败：{message}")
        QMessageBox.critical(self, "导出失败", message)

    def export_excel(self) -> None:
        if self.exporting:
            QMessageBox.information(self, "正在导出", "上一次导出仍在进行，请稍候。")
            return
        if not self.session:
            return
        if self.session.active:
            QMessageBox.warning(self, "测试进行中", "请先停止测试，再导出 Excel。")
            return
        if not self.session.samples:
            QMessageBox.warning(self, "没有数据", "本次测试没有有效采样，无法导出。")
            return
        template = Path(self.session.template_path) if self.session.template_path else resource_path(
            "assets", "templates", self.session.template_name
        )
        if not template.is_file():
            QMessageBox.critical(self, "模板不可用", f"找不到本次测试使用的模板：\n{template}")
            return
        safe_model = re.sub(r'[<>:"/\\|?*]+', "_", self.session.device_model) or "手机"
        safe_type = re.sub(r'[<>:"/\\|?*]+', "_", self.session.template_display_name) or "测试"
        default_name = f"{safe_model}_{safe_type}_{self.session.started_at:%Y%m%d_%H%M}.xlsx"
        default_path = exports_root() / default_name
        filename, _ = QFileDialog.getSaveFileName(self, "导出 Excel", str(default_path), "Excel 工作簿 (*.xlsx)")
        if not filename:
            return
        self.exporting = True
        self.export_button.setEnabled(False)
        self.start_button.setEnabled(False)
        self._refresh_mode_locks()
        self.log("正在生成 Excel……")
        # 持有一份参考，避免导出期间切换会话导致结果归属混乱。
        session = self.session
        self._launch_action_worker(
            lambda: export_session(session, filename, template),
            on_success=self._on_exported,
            on_failed=self._on_export_failed,
        )

    # ---------- 充电记录 ----------

    def _charging_device_model(self) -> str:
        """只读本地已填写/已保存的型号；不在界面线程同步调用 ADB。"""
        model = self.model_input.text().strip() or self.settings.get("device_model", "").strip()
        if model and self.model_input.text().strip() != model:
            self.model_input.setText(model)
        return model

    def _fetch_model_then_start_charging(self) -> None:
        if self._charging_model_pending or not self.serial:
            return
        self._charging_model_pending = True
        self.charge_status.setText("正在后台读取设备型号……")
        serial = self.serial
        self._launch_action_worker(
            lambda: ADBClient(self.adb_path).device_model(serial),
            on_success=self._on_charging_model_ready,
            on_failed=self._on_charging_model_failed,
        )

    def _on_charging_model_ready(self, result) -> None:
        self._charging_model_pending = False
        if self._closing:
            return
        model = str(result or "").strip()
        if model:
            self.model_input.setText(model)
            self.start_charging()
        else:
            self.charge_status.setText("未能读取设备型号，请在左侧填写设备型号后再开始。")
            QMessageBox.warning(self, "缺少设备型号", "未能自动读取设备型号，请在左侧填写设备型号后再开始充电记录。")

    def _on_charging_model_failed(self, message: str) -> None:
        self._charging_model_pending = False
        if self._closing:
            return
        self.charge_status.setText("设备型号读取失败，请手动填写后重试")
        QMessageBox.warning(self, "读取设备型号失败", f"{message}\n请核对连接状态，或在左侧“设备型号”中手动填写后重试。")

    def _find_resumable(self, model: str) -> dict | None:
        if not model:
            return None
        try:
            return find_resumable_session(model)
        except Exception:
            return None

    def charge_refresh_resume_hint(self) -> None:
        """根据是否存在可接续的上次充电记录，更新“继续记录”选项的提示与可用状态。"""
        model = self.model_input.text().strip()
        candidate = self._find_resumable(model) if (self.charge_follow_checkbox.isChecked() and not self.mode_busy) else None
        if candidate:
            event = candidate.get("resumable_event") or {}
            ended = candidate.get("ended_at") or ""
            self.charge_follow_checkbox.setToolTip(
                f"检测到上次充电记录在充电中停止：{event.get('mode_label') or '充电'}，"
                f"始于 {event.get('start_time')}，开始电量 {event.get('start_level')}%。"
            )
            self.charge_follow_checkbox.setEnabled(True)
        elif not self.mode_busy:
            self.charge_follow_checkbox.setToolTip("没有找到同一设备 12 小时内未结束的充电区间；开始后将新建记录。")

    def _auto_stop_charging_after_disconnect(self, reading) -> bool:
        """曾检测到电源连接后，明确读到物理断开（plugged == 0）时自动停止并保存充电记录。

        开始记录时尚未插线不会触发；未知电源字段或未知掩码位也不会被当作拔线。
        返回 True 表示本次采样触发了自动停止，调用方不要再刷新已停止会话的状态文案。
        """
        session = self.charge_session
        if not session or not session.active:
            return False
        if not is_unplugged(reading):
            self._charge_seen_power_connected = True
            return False
        if not self.charge_auto_stop_checkbox.isChecked() or not self._charge_seen_power_connected:
            return False
        self._charge_auto_stopped = True
        self.charge_log("检测到充电断开，正在自动停止充电记录并保存数据。")
        self._finish_charging()
        return True

    def start_charging(self) -> None:
        if not self._require_adb():
            return
        if not self.serial:
            QMessageBox.warning(self, "尚未连接", "请先连接手机，再开始充电记录。")
            return
        if self.session and self.session.active:
            QMessageBox.information(self, "测试进行中", "耗电测试正在进行，请先停止耗电测试，再开始充电记录。")
            return
        if self.charge_session and self.charge_session.active:
            QMessageBox.information(self, "记录进行中", "当前已有充电记录正在进行。")
            return
        model = self._charging_device_model()
        if not model and self.serial:
            self._fetch_model_then_start_charging()
            return
        model = model or "未命名设备"
        continue_from = None
        if self.charge_follow_checkbox.isChecked():
            continue_from = self._find_resumable(model)
        try:
            self.charge_session = ChargingSession(
                device_model=model,
                tester=self.charge_tester_input.text(),
                continue_from=continue_from,
            )
        except OSError as exc:
            QMessageBox.critical(self, "无法创建备份", str(exc))
            return

        self.charge_history = []
        self.charge_event_results = []
        self.charge_error_count = 0
        self._charge_seen_power_connected = False
        for label in (
            self.charge_level_value,
            self.charge_voltage_value,
            self.charge_temperature_value,
            self.charge_mode_value,
            self.charge_duration_value,
        ):
            label.setText("—")
        self.charge_curve.setData([], [])
        self._clear_charge_speed_curve()
        self.charge_level_card.set_value("—", "等待首次采样")
        self.charge_voltage_card.set_value("—", "等待首次采样")
        self.charge_temperature_card.set_value("—", "等待首次采样")
        self.charge_mode_card.set_value("—", "等待首次采样")
        self.charge_duration_card.set_value("—", "等待充电事件")
        self.charge_table.setRowCount(0)
        self._update_plot_footer(self.charge_points_label, self.charge_plot_state_label, 0, True)
        self.charge_worker = BatteryWorker(
            self.adb_path,
            self.serial,
            self.charge_interval_combo.currentData(),
            self,
            include_details=True,
        )
        self.charge_worker.reading_ready.connect(self.on_charge_reading)
        self.charge_worker.error_occurred.connect(self.on_charge_read_error)
        self.charge_worker.recovered.connect(self.on_charge_read_recovered)
        self.charge_worker.checkpoint_due.connect(self._request_checkpoint)
        self.charge_worker.start()
        self.charge_start_button.setEnabled(False)
        self.start_button.setEnabled(False)
        self.charge_stop_button.setEnabled(True)
        self.charge_export_button.setEnabled(False)
        self.charge_interval_combo.setEnabled(False)
        self.charge_follow_checkbox.setEnabled(False)
        self.charge_auto_stop_checkbox.setEnabled(False)
        self.charge_tester_input.setEnabled(False)
        self._sync_state_controls()
        self._update_plot_footer(self.charge_points_label, self.charge_plot_state_label, 0, True)
        self.charge_connection_status.setText(f"正在记录：{self.serial}\n设备：{model}")
        self.charge_backup_status.setText(_soft_wrap_path(f"自动备份：{self.charge_session.directory}"))
        self.charge_backup_status.setToolTip(str(self.charge_session.directory))
        self.charge_status.setText("正在等待首次采样……")
        self.charge_log(
            f"开始充电记录（{model}），采样间隔 {self.charge_interval_combo.currentData()} 秒。"
        )
        if self.charge_auto_stop_checkbox.isChecked():
            self.charge_log("已开启“充电断开自动停止”：检测到手机不再连接电源时将自动停止并保存记录。")
        if continue_from and continue_from.get("resumable_event"):
            self.charge_log("已接续上次会话中未结束的充电区间。")
            for note in self.charge_session.notes:
                self.charge_log(note)
            if self.charge_session.active_event:
                self._append_charge_event_row(self.charge_session.active_event)
        self.save_settings()

    def _request_checkpoint(self) -> None:
        """元数据只包含事件与统计摘要，体积很小；直接在主线程加锁原子写入，避免后台线程并发改同一 tmp 文件。"""
        session = self.charge_session
        if not session or not session.active:
            return
        try:
            session.checkpoint()
        except Exception as exc:
            self.charge_log(f"充电记录检查点保存失败：{exc}")

    def on_charge_reading(self, payload) -> None:
        if not self.charge_session or not self.charge_session.active:
            return
        reading, details = payload if isinstance(payload, tuple) else (payload, {})
        try:
            changes = self.charge_session.add_reading(reading, details or None)
        except Exception as exc:
            self.charge_log(f"充电采样备份失败：{exc}")
            return
        self.charge_history.append(self.charge_session.samples[-1])
        level = self.charge_session.samples[-1].get("level")
        count = len(self.charge_history)
        if level is None:
            level_text = "—"
        else:
            level_text = f"{level:.0f}" if float(level).is_integer() else f"{level:.1f}"
        self.charge_level_card.set_value(level_text, f"{reading.status} · 第 {count} 次采样", tone="green")
        self.charge_voltage_card.set_value(
            f"{reading.voltage_mv / 1000:.3f}" if reading.voltage_mv is not None else "—",
            f"最新读数 · {now_cn():%H:%M:%S}",
        )
        self.charge_temperature_card.set_value(
            f"{reading.temperature_c:.1f}" if reading.temperature_c is not None else "—",
            "电池温度",
            tone="amber" if (reading.temperature_c is not None and reading.temperature_c >= 40) else None,
        )
        if changes.get("event_started") is not None:
            event = changes["event_started"]
            started = _excel_time(event.get("start_time"))
            self.charge_log(
                f"开始充电：{event.get('mode_label')}，开始电量 {event.get('start_level')}%，时间 {started}。"
            )
            self._append_charge_event_row(event)
        finished = changes.get("event_finished")
        if finished is not None:
            self._on_charge_event_finished(finished)
        self.refresh_charge_plot()
        self.refresh_charge_speed_curve()
        if not self._auto_stop_charging_after_disconnect(reading):
            self._update_charge_status_labels(reading)
        self._refresh_header_context()

    def _on_charge_event_finished(self, event: dict) -> None:
        outcome = event.get("outcome")
        duration = format_charge_duration(event.get("duration_seconds"))
        added = event.get("added_percentage_points")
        level_text = f"，电量 {event.get('start_level')}% → {event.get('end_level')}%"
        if outcome == "full":
            self.charge_log(f"充电结束：{event.get('mode_label')}已充满，用时 {duration}{level_text}。")
        elif outcome == "mode_changed":
            self.charge_log(f"充电方式改变：{event.get('mode_label')}结束，用时 {duration}{level_text}。")
        elif outcome == "unplugged":
            self.charge_log(f"充电结束：{event.get('mode_label')}断开，用时 {duration}{level_text}。")
            if added is not None and added > 0:
                self.charge_log(f"本次充入 {added} 个百分点。")
        elif outcome == "not_charging":
            self.charge_log(f"充电结束：{event.get('mode_label')}已停止充电，用时 {duration}{level_text}。")
        elif outcome == "stopped":
            if self._charge_auto_stopped:
                self.charge_log(f"自动停止：检测到{event.get('mode_label') or '充电'}断开，已记录 {duration}{level_text}。")
            else:
                self.charge_log(f"记录停止：{event.get('mode_label')}仍在进行，已记录 {duration}{level_text}。")
        if event.get("event_id") is not None:
            self.charge_event_results.append(event)
            self._update_charge_event_row(event)

    def _charge_outcome_text(self, outcome: str | None) -> str:
        return {
            "full": "已充满",
            "unplugged": "断开电源",
            "not_charging": "停止充电",
            "mode_changed": "方式改变",
            "stopped": "停止记录",
            "recording": "进行中",
        }.get(outcome or "", "—")

    def _append_charge_event_row(self, event: dict) -> None:
        if not event:
            return
        row = self.charge_table.rowCount()
        self.charge_table.insertRow(row)
        outcome = event.get("outcome") or "recording"
        values = [
            str(event.get("event_id") or row + 1),
            event.get("mode_label") or "—",
            f"{event.get('start_level')}%" if event.get("start_level") is not None else "—",
            f"{event.get('end_level')}%" if event.get("end_level") is not None else "—",
            self._charge_added_text(event.get("added_percentage_points")),
            self._charge_outcome_text(outcome),
        ]
        for column, value in enumerate(values):
            self.charge_table.setItem(row, column, QTableWidgetItem(value))

    def _update_charge_event_row(self, event: dict) -> None:
        for row in range(self.charge_table.rowCount()):
            if self.charge_table.item(row, 0) and self.charge_table.item(row, 0).text() == str(event.get("event_id")):
                self.charge_table.item(row, 3).setText(
                    f"{event.get('end_level')}%" if event.get("end_level") is not None else "—"
                )
                self.charge_table.item(row, 4).setText(self._charge_added_text(event.get("added_percentage_points")))
                self.charge_table.item(row, 5).setText(self._charge_outcome_text(event.get("outcome")))
                return

    @staticmethod
    def _charge_added_text(added) -> str:
        if added is None:
            return "—"
        if added > 0:
            return f"+{added} 个百分点"
        return f"{added} 个百分点"

    def _update_charge_status_labels(self, reading=None) -> None:
        session = self.charge_session
        if not session or not session.active:
            return
        if session.active_event is not None:
            event = session.active_event
            duration = format_charge_duration(session.active_duration_seconds)
            next_level = event.get("max_level")
            self.charge_mode_value.setText(event.get("mode_label") or "充电中")
            self.charge_mode_card.set_value(self.charge_mode_value.text(), f"第 {event.get('event_id') or len(session.events)} 个充电事件", tone="green")
            self.charge_duration_value.setText(duration)
            self.charge_duration_card.set_value(duration, "充电进行中", tone="green")
            extra = f"，最高 {next_level}%" if next_level is not None and next_level != event.get("start_level") else ""
            self.charge_status.setText(
                f"{event.get('mode_label') or '充电中'}进行中\n已记录 {duration}{extra}，已记录 {len(session.samples)} 条采样"
            )
        else:
            self.charge_mode_value.setText(reading.status if reading is not None else "未在充电")
            self.charge_mode_card.set_value(self.charge_mode_value.text(), "持续监测中", tone="muted")
            self.charge_duration_value.setText("—")
            self.charge_duration_card.set_value("—", "等待充电事件", tone="muted")
            self.charge_status.setText(
                f"未在充电，持续监测中\n已记录 {len(session.samples)} 条采样，已捕获 {len(session.events)} 次充电"
            )

    def refresh_charge_plot(self, reset_range: bool = False) -> None:
        if reset_range:
            self._resume_plot_auto_range(self.charge_plot_widget)
        if not self.charge_history:
            self.charge_curve.setData([], [])
            self._update_plot_footer(self.charge_points_label, self.charge_plot_state_label, 0, False)
            return
        metric = self.charge_metric_combo.currentIndex()
        x = [sample["elapsed_seconds"] for sample in self.charge_history]
        if metric == 0:
            y = [sample["level"] if sample.get("level") is not None else math.nan for sample in self.charge_history]
            self.charge_plot_widget.setLabel("left", "电量 (%)")
            self._set_plot_y_range(self.charge_plot_widget, x, y, clamp=(0.0, 100.0), padding_ratio=0.06, min_span=4.0)
        elif metric == 1:
            y = [sample["voltage_mv"] / 1000 if sample.get("voltage_mv") is not None else math.nan for sample in self.charge_history]
            self.charge_plot_widget.setLabel("left", "电压 (V)")
            self._set_plot_y_range(self.charge_plot_widget, x, y, padding_ratio=0.12, min_span=0.05)
        else:
            y = [sample.get("temperature_c") if sample.get("temperature_c") is not None else math.nan for sample in self.charge_history]
            self.charge_plot_widget.setLabel("left", "温度 (°C)")
            self._set_plot_y_range(self.charge_plot_widget, x, y, padding_ratio=0.12, min_span=1.0)
        self.charge_curve.setData(x, y)
        running = bool(self.charge_session and self.charge_session.active)
        self._update_plot_footer(self.charge_points_label, self.charge_plot_state_label, len(self.charge_history), running)

    def _clear_charge_speed_curve(self) -> None:
        self.charge_speed_curve.setData([], [])
        for label in self.charge_speed_labels:
            self.charge_speed_plot_widget.removeItem(label)
        self.charge_speed_labels = []
        if not self._plot_manual_range.get(self.charge_speed_plot_widget):
            self.charge_speed_plot_widget.setXRange(0, 5, padding=0)
            self.charge_speed_plot_widget.setYRange(0, 100, padding=0)

    def refresh_charge_speed_curve(self) -> None:
        """用与导出 Excel 相同的 event_curve_for_session 节点刷新充电速度曲线。"""
        if not self.charge_session:
            self._clear_charge_speed_curve()
            return
        nodes = event_curve_for_session(self.charge_session)
        if not nodes:
            self._clear_charge_speed_curve()
            return
        x = [float(node["minutes"]) for node in nodes]
        y = [float(node["level"]) for node in nodes]
        self.charge_speed_curve.setData(x, y)
        label_color = current_palette().chart_label
        if len(self.charge_speed_labels) == len(nodes):
            for item, node in zip(self.charge_speed_labels, nodes):
                item.setText(format_curve_level(node["level"]), color=label_color)
                item.setPos(float(node["minutes"]), float(node["level"]))
        else:
            for label in self.charge_speed_labels:
                self.charge_speed_plot_widget.removeItem(label)
            self.charge_speed_labels = []
            for node in nodes:
                item = pg.TextItem(format_curve_level(node["level"]), color=label_color, anchor=(0.5, 1.3))
                item.setPos(float(node["minutes"]), float(node["level"]))
                self.charge_speed_plot_widget.addItem(item)
                self.charge_speed_labels.append(item)
        step, upper = chart_axis_limits(nodes)
        axis = self.charge_speed_plot_widget.getAxis("bottom")
        axis.setTicks([[(tick, str(int(tick) if float(tick).is_integer() else tick)) for tick in _axis_ticks(0, upper, step)]])
        if not self._plot_manual_range.get(self.charge_speed_plot_widget):
            self.charge_speed_plot_widget.setXRange(0, upper, padding=0.02)
            self.charge_speed_plot_widget.setYRange(0, 100, padding=0.02)

    def _set_plot_y_range(
        self,
        plot_widget,
        x: list[float],
        y: list[float],
        clamp: tuple[float, float] | None = None,
        padding_ratio: float = 0.1,
        min_span: float = 0.0,
    ) -> None:
        self._apply_plot_y_range(plot_widget, x, y, clamp, padding_ratio, min_span)

    def on_charge_read_error(self, message: str) -> None:
        self.charge_error_count += 1
        self.charge_connection_status.setText("读取暂时失败，将在下个周期自动重试")
        if self.charge_error_count == 1 or self.charge_error_count % 10 == 0:
            self.charge_log(message)

    def on_charge_read_recovered(self) -> None:
        self.charge_connection_status.setText(f"正在记录：{self.serial}")
        self.charge_log("手机数据读取已恢复。")
        self.charge_error_count = 0

    def stop_charging(self) -> None:
        if not self.charge_session or not self.charge_session.active:
            return
        answer = QMessageBox.question(
            self,
            "停止充电记录",
            "确定停止充电记录吗？已采集数据会保留，可继续导出 Excel。\n若停止时仍在充电，下次可从上个未结束区间继续记录。",
        )
        if answer == QMessageBox.Yes:
            self._finish_charging()

    def _finish_charging(self) -> None:
        if not self.charge_session or not self.charge_session.active:
            return
        auto_stopped = self._charge_auto_stopped
        self._charge_auto_stopped = False
        if self.charge_worker is not None:
            self._stop_battery_worker(self.charge_worker)
        changes = self.charge_session.finish("unplugged" if auto_stopped else "stopped")
        finished = changes.get("event_finished") if changes else None
        if finished is not None:
            self._update_charge_event_row(finished)
            self._on_charge_event_finished(finished)
        elif self.charge_session.resumable_event:
            event = self.charge_session.resumable_event
            self._update_charge_event_row(event)
        self.charge_mode_value.setText("未在充电")
        self.charge_mode_card.set_value("已停止", "本次充电记录已结束", tone="muted")
        self.charge_duration_value.setText("—")
        self.charge_duration_card.set_value("—", "等待充电事件", tone="muted")
        self.charge_start_button.setEnabled(True)
        self.charge_stop_button.setEnabled(False)
        self.charge_export_button.setEnabled(bool(self.charge_session.samples))
        self.charge_interval_combo.setEnabled(True)
        self.charge_follow_checkbox.setEnabled(True)
        self.charge_auto_stop_checkbox.setEnabled(True)
        self.charge_tester_input.setEnabled(True)
        self.charge_connection_status.setText(f"已连接：{self.serial}（当前未记录）")
        self.charge_refresh_resume_hint()
        if auto_stopped:
            summary = (
                f"检测到充电断开，已自动停止充电记录，共保存 {len(self.charge_session.samples)} 条采样、"
                f"{len(self.charge_session.events)} 个充电事件。"
                "\n可点击“导出充电记录 Excel”。"
            )
        else:
            summary = f"充电记录已停止，共保存 {len(self.charge_session.samples)} 条采样、{len(self.charge_session.events)} 个充电事件。"
            if self.charge_session.resumable_event:
                summary += "\n停止时仍在充电，下次开始时可勾选“继续记录”接续。"
        self.charge_status.setText(summary)
        if auto_stopped:
            self.charge_log("检测到充电断开，充电记录已自动停止。")
        else:
            self.charge_log(f"充电记录停止，共保存 {len(self.charge_session.samples)} 条采样。")
        self.refresh_charge_speed_curve()
        self._refresh_mode_locks()
        self._sync_state_controls()
        self._update_plot_footer(self.charge_points_label, self.charge_plot_state_label, len(self.charge_history), False)

    def _on_charge_exported(self, path) -> None:
        self.charge_exporting = False
        if self._closing:
            return
        self.charge_export_button.setEnabled(bool(self.charge_session and self.charge_session.samples))
        self.charge_start_button.setEnabled(True)
        self._refresh_mode_locks()
        self.charge_log(f"充电记录 Excel 导出成功：{path}")
        QMessageBox.information(self, "导出完成", f"Excel 已生成：\n{path}")

    def _on_charge_export_failed(self, message: str) -> None:
        self.charge_exporting = False
        if self._closing:
            return
        self.charge_export_button.setEnabled(bool(self.charge_session and self.charge_session.samples))
        self.charge_start_button.setEnabled(True)
        self._refresh_mode_locks()
        self.charge_log(f"充电记录 Excel 导出失败：{message}")
        QMessageBox.critical(self, "导出失败", message)

    def export_charge_excel(self) -> None:
        if self.charge_exporting:
            QMessageBox.information(self, "正在导出", "上一次导出仍在进行，请稍候。")
            return
        if not self.charge_session:
            return
        if self.charge_session.active:
            QMessageBox.warning(self, "记录进行中", "请先停止充电记录，再导出 Excel。")
            return
        if not self.charge_session.samples:
            QMessageBox.warning(self, "没有数据", "本次充电记录没有有效采样，无法导出。")
            return
        safe_model = re.sub(r'[<>:"/\\|?*]+', "_", self.charge_session.device_model) or "手机"
        default_name = f"{safe_model}_充电记录_{self.charge_session.started_at:%Y%m%d_%H%M}.xlsx"
        default_path = exports_root() / default_name
        filename, _ = QFileDialog.getSaveFileName(self, "导出充电记录 Excel", str(default_path), "Excel 工作簿 (*.xlsx)")
        if not filename:
            return
        self.charge_exporting = True
        self.charge_export_button.setEnabled(False)
        self.charge_start_button.setEnabled(False)
        self._refresh_mode_locks()
        self.charge_log("正在生成充电记录 Excel……")
        session = self.charge_session
        self._launch_action_worker(
            lambda: export_charging_session(session, filename),
            on_success=self._on_charge_exported,
            on_failed=self._on_charge_export_failed,
        )

    def _stop_action_worker(self) -> None:
        deadline = time.monotonic() + 6.0
        for worker in list(self._action_workers):
            remaining_ms = max(0, int((deadline - time.monotonic()) * 1000))
            if worker.isRunning():
                worker.wait(remaining_ms)
            if worker.isRunning():
                worker.setParent(None)
                _track_detached_thread(worker)

    def closeEvent(self, event) -> None:
        if self.session and self.session.active:
            answer = QMessageBox.question(self, "退出软件", "测试仍在进行。退出前是否停止并保存已采集数据？")
            if answer != QMessageBox.Yes:
                event.ignore()
                return
        if self.charge_session and self.charge_session.active:
            answer = QMessageBox.question(self, "退出软件", "充电记录仍在进行。退出前是否停止并保存已采集数据？")
            if answer != QMessageBox.Yes:
                event.ignore()
                return

        self._closing = True
        try:
            theme_signals().themeChanged.disconnect(self._on_global_theme_changed)
        except (TypeError, RuntimeError):
            pass
        self.timer.stop()
        if self.session and self.session.active:
            self._finish_session()
        if self.charge_session and self.charge_session.active:
            self._finish_charging()
        else:
            self._stop_battery_worker(self.charge_worker)
        self._stop_battery_worker(self.worker)
        self._stop_action_worker()
        self._clear_border_cursor()
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        self.save_settings()
        event.accept()


def _excel_time(value: str | None) -> str:
    if not value:
        return "—"
    try:
        return value[11:19]
    except Exception:
        return value


def _axis_ticks(start: float, end: float, step: float) -> list[float]:
    ticks: list[float] = []
    value = start
    while value <= end + 1e-6:
        ticks.append(round(value, 6))
        value += step
    return ticks
