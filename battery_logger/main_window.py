import ctypes
import math
import re
import sys
from pathlib import Path

import pyqtgraph as pg
from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QStyle,
    QSystemTrayIcon,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from .adb import ADBClient, ADBError, find_adb
from .exporter import export_session
from .pairing_dialog import PairingDialog
from .paths import exports_root, resource_path
from .session import RecordingSession, now_cn
from .settings import SettingsStore
from .template_settings_dialog import TemplateSettingsDialog
from .templates import TemplateManager, format_duration
from .workers import ADBActionWorker, BatteryWorker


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
    def __init__(self):
        super().__init__()
        self.setWindowTitle("ADB 电量记录仪")
        self.setWindowIcon(QIcon(str(resource_path("assets", "icons", "app.png"))))
        self.resize(1320, 850)
        self.settings_store = SettingsStore()
        self.settings = self.settings_store.load()
        self.template_manager = TemplateManager()
        self.serial = None
        self.session = None
        self.worker = None
        self.action_worker = None
        self.exporting = False
        self.sample_history = []
        self.read_error_count = 0
        self._reminded_stage = None
        self._alert_dialog = None
        self.tray_icon = None
        try:
            self.adb_path = find_adb()
        except ADBError:
            self.adb_path = None

        self._build_ui()
        self._setup_tray_icon()
        self._reload_templates()
        self._load_settings()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(500)
        if not self.adb_path:
            self.connection_status.setText("未找到 ADB，请检查软件组件。")
            self.log("未找到 ADB，配对、连接和采集不可用。")
        if self.template_manager.load_warning:
            self.log(self.template_manager.load_warning)

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)

        title = QLabel("ADB 电量记录仪")
        title.setObjectName("appTitle")
        subtitle = QLabel("无线采集 · 实时曲线 · 阶段汇总 · Excel 导出")
        subtitle.setObjectName("appSubtitle")
        root.addWidget(title)
        root.addWidget(subtitle)

        splitter = QSplitter()
        root.addWidget(splitter, 1)
        left = QWidget()
        left.setMinimumWidth(340)
        left.setMaximumWidth(410)
        left_layout = QVBoxLayout(left)
        splitter.addWidget(left)

        connection_group = QGroupBox("1｜手机连接")
        connection_form = QFormLayout(connection_group)
        self.address_input = QLineEdit()
        self.address_input.setPlaceholderText("IP:连接端口")
        connection_form.addRow("连接地址", self.address_input)
        connection_buttons = QHBoxLayout()
        self.pair_button = QPushButton("配对引导")
        self.connect_button = QPushButton("连接")
        self.pair_button.clicked.connect(self.open_pairing)
        self.connect_button.clicked.connect(self.connect_phone)
        connection_buttons.addWidget(self.pair_button)
        connection_buttons.addWidget(self.connect_button)
        connection_form.addRow(connection_buttons)
        self.connection_status = QLabel("尚未连接")
        self.connection_status.setWordWrap(True)
        self.connection_status.setObjectName("statusText")
        connection_form.addRow(self.connection_status)
        left_layout.addWidget(connection_group)

        preset_group = QGroupBox("2｜测试预设")
        preset_form = QFormLayout(preset_group)
        self.model_input = QLineEdit()
        self.model_input.setPlaceholderText("例如 Xiaomi 15 Pro")
        self.tester_input = QLineEdit()
        self.tester_input.setPlaceholderText("测试人姓名")
        self.test_type_combo = QComboBox()
        self.test_type_combo.currentIndexChanged.connect(self._update_template_plan)
        self.interval_combo = QComboBox()
        for seconds in (1, 2, 5, 10):
            self.interval_combo.addItem(f"{seconds} 秒", seconds)
        preset_form.addRow("设备型号", self.model_input)
        preset_form.addRow("测试人", self.tester_input)
        preset_form.addRow("测试模板", self.test_type_combo)
        preset_form.addRow("采样间隔", self.interval_combo)
        self.template_menu = QMenu(self)
        self.download_template_action = self.template_menu.addAction("下载当前模板")
        self.edit_template_action = self.template_menu.addAction("编辑当前模板")
        self.import_template_action = self.template_menu.addAction("导入新模板")
        self.download_template_action.triggered.connect(self.download_current_template)
        self.edit_template_action.triggered.connect(self.edit_current_template)
        self.import_template_action.triggered.connect(self.import_template)
        self.template_settings_button = QPushButton("模板设置菜单")
        self.template_settings_button.setMenu(self.template_menu)
        preset_form.addRow(self.template_settings_button)
        left_layout.addWidget(preset_group)

        session_group = QGroupBox("3｜测试控制")
        session_layout = QVBoxLayout(session_group)
        self.stage_status = QLabel("未开始测试")
        self.stage_status.setWordWrap(True)
        self.backup_status = QLabel("开始测试后显示自动备份位置")
        self.backup_status.setWordWrap(True)
        self.backup_status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        session_layout.addWidget(self.stage_status)
        session_layout.addWidget(self.backup_status)
        self.start_button = QPushButton("开始测试")
        self.start_button.setObjectName("primaryButton")
        self.end_stage_button = QPushButton("结束本阶段")
        self.begin_stage_button = QPushButton("开始下一阶段")
        self.stop_button = QPushButton("停止测试")
        self.export_button = QPushButton("导出 Excel")
        self.start_button.clicked.connect(self.start_test)
        self.end_stage_button.clicked.connect(self.end_current_stage)
        self.begin_stage_button.clicked.connect(self.start_next_stage)
        self.stop_button.clicked.connect(self.stop_test)
        self.export_button.clicked.connect(self.export_excel)
        self.end_stage_button.setEnabled(False)
        self.begin_stage_button.setEnabled(False)
        self.stop_button.setEnabled(False)
        self.export_button.setEnabled(False)
        session_layout.addWidget(self.start_button)
        session_layout.addWidget(self.end_stage_button)
        session_layout.addWidget(self.begin_stage_button)
        session_layout.addWidget(self.stop_button)
        session_layout.addWidget(self.export_button)
        left_layout.addWidget(session_group)
        left_layout.addStretch(1)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        splitter.addWidget(right)
        splitter.setStretchFactor(1, 1)

        stats_layout = QGridLayout()
        self.level_value = self._stat_card(stats_layout, 0, "当前电量", "—")
        self.voltage_value = self._stat_card(stats_layout, 1, "电压", "—")
        self.temperature_value = self._stat_card(stats_layout, 2, "温度", "—")
        self.charge_value = self._stat_card(stats_layout, 3, "状态", "—")
        right_layout.addLayout(stats_layout)

        chart_header = QHBoxLayout()
        chart_header.addWidget(QLabel("实时曲线"))
        chart_header.addStretch(1)
        chart_header.addWidget(QLabel("显示指标"))
        self.metric_combo = QComboBox()
        self.metric_combo.addItems(["电量 (%)", "电压 (V)", "温度 (°C)"])
        self.metric_combo.currentIndexChanged.connect(self.refresh_plot)
        chart_header.addWidget(self.metric_combo)
        right_layout.addLayout(chart_header)
        self.plot_widget = pg.PlotWidget(background="w")
        self.plot_widget.showGrid(x=True, y=True, alpha=0.18)
        self.plot_widget.setLabel("bottom", "总经过时间", units="s")
        self.plot_widget.getAxis("bottom").enableAutoSIPrefix(False)
        self.plot_widget.setLabel("left", "电量", units="%")
        self.plot_widget.setMouseEnabled(x=True, y=False)
        self.curve = self.plot_widget.plot([], [], pen=pg.mkPen("#4F6BED", width=2), connect="finite")
        right_layout.addWidget(self.plot_widget, 1)

        right_layout.addWidget(QLabel("阶段汇总"))
        self.stage_table = QTableWidget(0, 6)
        self.stage_table.setHorizontalHeaderLabels(["阶段", "测试项目", "开始电量", "结束电量", "消耗电量", "状态"])
        self.stage_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.stage_table.verticalHeader().setVisible(False)
        self.stage_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.stage_table.setMinimumHeight(175)
        right_layout.addWidget(self.stage_table)

        right_layout.addWidget(QLabel("运行日志"))
        self.log_output = QPlainTextEdit()
        self.log_output.setReadOnly(True)
        self.log_output.setMaximumBlockCount(300)
        self.log_output.setMinimumHeight(105)
        right_layout.addWidget(self.log_output)

        arrow_path = resource_path("assets", "icons", "dropdown_arrow.png").as_posix()
        self.setStyleSheet(
            "QMainWindow, QWidget { background: #F4F6FA; color: #182347; font-family: 'Microsoft YaHei UI'; font-size: 13px; }"
            "QLabel#appTitle { font-size: 25px; font-weight: 700; }"
            "QLabel#appSubtitle { color: #68728A; margin-bottom: 8px; }"
            "QGroupBox { background: white; border: 1px solid #DFE3EC; border-radius: 8px; margin-top: 12px; padding-top: 12px; font-weight: 600; }"
            "QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 4px; }"
            "QLineEdit, QComboBox, QPlainTextEdit, QTableWidget { background: white; border: 1px solid #D5DAE5; border-radius: 5px; padding: 5px; }"
            "QComboBox { min-height: 24px; padding: 4px 34px 4px 10px; selection-background-color: #E7ECFF; selection-color: #182347; }"
            "QComboBox:hover { border-color: #9EACD9; background: #FBFCFF; }"
            "QComboBox:focus { border: 1px solid #4F6BED; }"
            "QComboBox:disabled { color: #9AA3B5; background: #F0F1F4; border-color: #E2E5EB; }"
            "QComboBox::drop-down { subcontrol-origin: padding; subcontrol-position: top right; width: 30px; border: none; background: transparent; }"
            f"QComboBox::down-arrow {{ image: url({arrow_path}); width: 14px; height: 14px; }}"
            "QComboBox QAbstractItemView { background: white; color: #182347; border: 1px solid #D5DAE5; border-radius: 7px; padding: 5px; outline: 0; selection-background-color: #E7ECFF; selection-color: #182347; }"
            "QComboBox QAbstractItemView::item { min-height: 30px; padding: 3px 9px; border-radius: 4px; }"
            "QComboBox QAbstractItemView::item:hover { background: #F0F3FF; }"
            "QComboBox QAbstractItemView::item:selected { background: #E7ECFF; color: #182347; }"
            "QPushButton { background: #E9EDF5; border: 0; border-radius: 5px; padding: 8px 12px; }"
            "QPushButton:hover { background: #DCE3F1; }"
            "QPushButton:disabled { color: #9AA3B5; background: #F0F1F4; }"
            "QPushButton#primaryButton { background: #4F6BED; color: white; font-weight: 600; }"
            "QPushButton#primaryButton:hover { background: #3F5CD2; }"
            "QPushButton#primaryButton:disabled { background: #B9C3E8; color: #F4F6FA; }"
            "QFrame#statCard { background: white; border: 1px solid #DFE3EC; border-radius: 8px; }"
            "QLabel#statValue { font-size: 20px; font-weight: 700; color: #4F6BED; }"
            "QLabel#statusText { color: #68728A; font-weight: 400; }"
            "QMessageBox { background: white; }"
        )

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
        return value_label

    def _reload_templates(self, selected_id: str | None = None) -> None:
        selected_id = selected_id or self.test_type_combo.currentData()
        self.test_type_combo.clear()
        for template in self.template_manager.list_templates():
            label = template.display_name
            self.test_type_combo.addItem(label, template.template_id)
        index = self.test_type_combo.findData(selected_id)
        self.test_type_combo.setCurrentIndex(index if index >= 0 else 0)
        self._update_template_plan()

    def _update_template_plan(self, *_args) -> None:
        template_id = self.test_type_combo.currentData()
        if not template_id:
            self.template_settings_button.setToolTip("")
            return
        try:
            template = self.template_manager.get(template_id)
        except KeyError:
            self.template_settings_button.setToolTip("")
            return
        durations = "、".join(
            f"{index + 1}. {name}：{format_duration(minutes)}"
            for index, (name, minutes) in enumerate(zip(template.stage_names, template.stage_durations_minutes))
        )
        self.template_settings_button.setToolTip(f"{template.display_name}\n{durations}")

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

    def _load_settings(self) -> None:
        self.address_input.setText(self.settings.get("connection_address", ""))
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

    def save_settings(self) -> None:
        self.settings_store.save({
            "device_model": self.model_input.text().strip(),
            "tester": self.tester_input.text().strip(),
            "connection_address": self.address_input.text().strip(),
            "test_type": self.test_type_combo.currentText(),
            "template_id": self.test_type_combo.currentData(),
            "sample_interval": self.interval_combo.currentData(),
        })

    def log(self, message: str) -> None:
        self.log_output.appendPlainText(f"[{now_cn():%H:%M:%S}] {message}")

    def _require_adb(self) -> bool:
        if self.adb_path:
            return True
        QMessageBox.critical(self, "缺少 ADB", "未找到 ADB 组件，请重新安装或检查软件目录。")
        return False

    def open_pairing(self) -> None:
        if not self._require_adb():
            return
        dialog = PairingDialog(self.adb_path, self)
        dialog.connection_address.setText(self.address_input.text())
        dialog.connected.connect(self._on_connected)
        dialog.exec()

    def connect_phone(self) -> None:
        if not self._require_adb():
            return
        address = self.address_input.text().strip()
        client = ADBClient(self.adb_path)

        def connect_and_read_model():
            output = client.connect(address)
            try:
                model = client.device_model(address)
            except Exception:
                model = ""
            return address, model, output

        self.connect_button.setEnabled(False)
        self.connection_status.setText("正在连接手机……")
        self.action_worker = ADBActionWorker(connect_and_read_model, self)
        self.action_worker.succeeded.connect(self._on_action_connected)
        self.action_worker.failed.connect(self._on_connection_failed)
        self.action_worker.start()

    def _on_action_connected(self, result) -> None:
        address, model, output = result
        self.address_input.setText(address)
        self._on_connected(address, model)
        self.log(output)

    def _on_connected(self, address: str, model: str) -> None:
        self.serial = address
        self.address_input.setText(address)
        if model:
            self.model_input.setText(model)
        self.connect_button.setEnabled(True)
        self.connection_status.setText(f"已连接：{address}\n设备：{model or '型号未读取'}")
        self.log(f"手机连接成功：{address}（{model or '型号未知'}）")
        self.save_settings()

    def _on_connection_failed(self, message: str) -> None:
        self.connect_button.setEnabled(True)
        self.connection_status.setText("连接失败")
        self.log(f"连接失败：{message}")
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
        self._prepare_stage_table()
        self.worker = BatteryWorker(self.adb_path, self.serial, self.interval_combo.currentData(), self)
        self.worker.reading_ready.connect(self.on_reading)
        self.worker.error_occurred.connect(self.on_read_error)
        self.worker.recovered.connect(self.on_read_recovered)
        self.worker.start()
        self.start_button.setEnabled(False)
        self.end_stage_button.setEnabled(True)
        self.begin_stage_button.setEnabled(False)
        self.stop_button.setEnabled(True)
        self.export_button.setEnabled(False)
        self.test_type_combo.setEnabled(False)
        self.template_settings_button.setEnabled(False)
        self.interval_combo.setEnabled(False)
        self.connection_status.setText(f"正在采集：{self.serial}")
        self.backup_status.setText(f"自动备份：{self.session.directory}")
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
        self.level_value.setText(f"{fraction * 100:.0f}%" if fraction is not None else "—")
        self.voltage_value.setText(f"{reading.voltage_mv / 1000:.3f} V" if reading.voltage_mv is not None else "—")
        self.temperature_value.setText(f"{reading.temperature_c:.1f} °C" if reading.temperature_c is not None else "—")
        self.charge_value.setText(reading.status)
        self.refresh_plot()

    def refresh_plot(self) -> None:
        if not self.sample_history:
            self.curve.setData([], [])
            return
        metric = self.metric_combo.currentIndex()
        x = [sample["elapsed_seconds"] for sample in self.sample_history]
        if metric == 0:
            y = [
                sample["level"] / (sample.get("scale") or 100) * 100
                if sample.get("level") is not None else math.nan
                for sample in self.sample_history
            ]
            self.plot_widget.setLabel("left", "电量", units="%")
            self._set_auto_y_range(x, y, clamp=(0.0, 100.0), padding_ratio=0.06, min_span=4.0)
        elif metric == 1:
            y = [sample["voltage_mv"] / 1000 if sample.get("voltage_mv") is not None else math.nan for sample in self.sample_history]
            self.plot_widget.setLabel("left", "电压", units="V")
            self._set_auto_y_range(x, y, padding_ratio=0.12, min_span=0.05)
        else:
            y = [sample.get("temperature_c") if sample.get("temperature_c") is not None else math.nan for sample in self.sample_history]
            self.plot_widget.setLabel("left", "温度", units="°C")
            self._set_auto_y_range(x, y, padding_ratio=0.12, min_span=1.0)
        self.curve.setData(x, y)

    def _set_auto_y_range(
        self,
        x: list[float],
        y: list[float],
        clamp: tuple[float, float] | None = None,
        padding_ratio: float = 0.1,
        min_span: float = 0.0,
    ) -> None:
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
        self.plot_widget.setYRange(low, high, padding=0)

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
            self.worker.stop()
            self.worker.wait(15000)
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
        self.log(f"测试停止，共保存 {len(self.session.samples)} 条有效采样。")

    def _on_exported(self, path) -> None:
        self.exporting = False
        self.export_button.setEnabled(bool(self.session and self.session.samples))
        self.start_button.setEnabled(True)
        self.log(f"Excel 导出成功：{path}")
        QMessageBox.information(self, "导出完成", f"Excel 已生成：\n{path}")

    def _on_export_failed(self, message: str) -> None:
        self.exporting = False
        self.export_button.setEnabled(bool(self.session and self.session.samples))
        self.start_button.setEnabled(True)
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
        self.log("正在生成 Excel……")
        # 持有一份参考，避免导出期间切换会话导致结果归属混乱。
        session = self.session
        worker = ADBActionWorker(lambda: export_session(session, filename, template), self)
        self.action_worker = worker
        worker.succeeded.connect(self._on_exported)
        worker.failed.connect(self._on_export_failed)
        worker.start()

    def _stop_action_worker(self) -> None:
        worker = self.action_worker
        if worker is not None and worker.isRunning():
            worker.wait(5000)

    def closeEvent(self, event) -> None:
        if self.session and self.session.active:
            answer = QMessageBox.question(self, "退出软件", "测试仍在进行。退出前是否停止并保存已采集数据？")
            if answer != QMessageBox.Yes:
                event.ignore()
                return
            self._finish_session()
        self._stop_action_worker()
        self.save_settings()
        event.accept()
