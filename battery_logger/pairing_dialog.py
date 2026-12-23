from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from PySide6.QtCore import Qt

from .adb import ADBClient, ADBError
from .ui_theme import SECONDARY, icon, icon_label, set_property
from .ui_widgets import card_frame, field_label, section_label
from .workers import ADBActionWorker

_DETACHED_DIALOG_WORKERS: set = set()


class PairingDialog(QDialog):
    connected = Signal(str, str)

    def __init__(self, adb_path, parent=None):
        super().__init__(parent)
        self.adb_path = adb_path
        self.worker = None
        self._closed = False
        self._raw_error = ""
        self.setWindowTitle("无线 ADB 配对引导")
        self.setMinimumWidth(520)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 16, 18, 16)
        outer.setSpacing(12)

        heading = QHBoxLayout()
        heading.setSpacing(8)
        heading.addWidget(icon_label("link", "#E4002B", 16))
        title = QLabel("无线 ADB 配对引导")
        title.setObjectName("dialogTitle")
        heading.addWidget(title)
        sub = QLabel("WIRELESS ADB PAIRING GUIDE")
        sub.setObjectName("dialogSub")
        heading.addWidget(sub)
        heading.addStretch(1)
        outer.addLayout(heading)

        guide_card, guide_layout = card_frame()
        guide_layout.setContentsMargins(14, 12, 14, 12)
        guide_layout.setSpacing(6)
        guide_layout.addWidget(field_label("操作步骤"))
        guide = QLabel(
            "1. 手机与电脑连接同一个 Wi-Fi。\n"
            "2. 手机打开“开发者选项”→“无线调试”。\n"
            "3. 点击“使用配对码配对设备”，把弹窗中的 IP:端口填入“配对地址”，并输入六位配对码。\n"
            "4. 配对成功后，返回无线调试首页，把“IP 地址和端口”填入“连接地址”。\n\n"
            "注意：配对端口与连接端口通常不同；配对码只使用一次，软件不会保存。"
        )
        guide.setWordWrap(True)
        guide.setObjectName("mutedText")
        guide_layout.addWidget(guide)
        outer.addWidget(guide_card)

        form_card, form_layout = card_frame()
        form_layout.setContentsMargins(14, 12, 14, 12)
        form_layout.setSpacing(8)
        form_card.setObjectName("softCard")
        form_layout.addWidget(section_label("配对与连接"))

        self.pair_address = QLineEdit()
        self.pair_address.setPlaceholderText("例如 192.168.1.8:37001")
        self.pair_code = QLineEdit()
        self.pair_code.setPlaceholderText("手机弹窗显示的六位配对码")
        self.connection_address = QLineEdit()
        self.connection_address.setPlaceholderText("例如 192.168.1.8:41123")
        form = QFormLayout()
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(8)
        form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        form.addRow(field_label("配对地址"), self.pair_address)
        form.addRow(field_label("配对码"), self.pair_code)
        form.addRow(field_label("连接地址"), self.connection_address)
        form_layout.addLayout(form)
        outer.addWidget(form_card)

        self.pair_button = QPushButton("开始配对")
        self.pair_button.setObjectName("primaryButton")
        self.pair_button.setIcon(icon("link", "#FFFFFF", 13))
        self.pair_button.setCursor(Qt.PointingHandCursor)
        self.connect_button = QPushButton("连接手机")
        self.connect_button.setObjectName("darkButton")
        self.connect_button.setIcon(icon("wifi", "#FFFFFF", 13))
        self.connect_button.setCursor(Qt.PointingHandCursor)
        self.refresh_button = QPushButton("刷新端口")
        self.refresh_button.setObjectName("ghostButton")
        self.refresh_button.setIcon(icon("refresh", "#4A566B", 13))
        self.refresh_button.setCursor(Qt.PointingHandCursor)
        self.refresh_button.setToolTip("已连接过但无线调试端口变化导致连接被拒绝时，尝试在上次 USB 连接下读取手机新端口")
        self.pair_button.clicked.connect(self.start_pairing)
        self.connect_button.clicked.connect(self.start_connection)
        self.refresh_button.clicked.connect(self.start_refresh)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addWidget(self.pair_button)
        buttons.addWidget(self.connect_button)
        buttons.addWidget(self.refresh_button)
        buttons.addStretch(1)
        outer.addLayout(buttons)

        self.status = QLabel("请先完成配对；如果手机此前已配对，可直接尝试连接。")
        self.status.setWordWrap(True)
        self.status.setObjectName("statusBox")
        set_property(self.status, "tone", "idle")
        outer.addWidget(self.status)

    def _set_status(self, text: str, tone: str) -> None:
        self.status.setText(text)
        set_property(self.status, "tone", tone)

    def _set_busy(self, busy: bool) -> None:
        self.pair_button.setEnabled(not busy)
        self.connect_button.setEnabled(not busy)
        self.refresh_button.setEnabled(not busy)

    def done(self, result: int) -> None:
        self._closed = True
        worker = self.worker
        if worker is not None and worker.isRunning():
            worker.setParent(None)
            _DETACHED_DIALOG_WORKERS.add(worker)
            worker.finished.connect(lambda w=worker: _DETACHED_DIALOG_WORKERS.discard(w))
            worker.finished.connect(worker.deleteLater)
        super().done(result)

    def _run(self, action, on_success) -> None:
        if self._closed or (self.worker is not None and self.worker.isRunning()):
            return
        self._raw_error = ""
        self._set_busy(True)
        self._set_status("正在通过 ADB 与手机通信，请稍候……", "linking")
        self.worker = ADBActionWorker(action, self)
        self.worker.succeeded.connect(on_success)
        self.worker.failed.connect(self._on_failure)
        self.worker.raw_failed.connect(self._on_raw_failure)
        self.worker.finished.connect(self.worker.deleteLater)
        self.worker.start()

    def start_pairing(self) -> None:
        client = ADBClient(self.adb_path)
        address = self.pair_address.text()
        code = self.pair_code.text()
        self._run(lambda: client.pair(address, code), self._on_paired)

    def _on_paired(self, output: str) -> None:
        if self._closed:
            return
        self._set_busy(False)
        self.pair_code.clear()
        self._set_status(f"配对成功。{output}\n请继续填写连接地址并点击“连接手机”。", "ready")

    def start_connection(self) -> None:
        client = ADBClient(self.adb_path)
        address = self.connection_address.text().strip()

        def connect_and_read_model():
            output = client.connect(address)
            try:
                model = client.device_model(address)
            except Exception:
                # 连接已建立时型号读取失败不应判定为连接失败，交由用户手动填写。
                model = ""
            return address, model, output

        self._run(connect_and_read_model, self._on_connected)

    def start_refresh(self) -> None:
        client = ADBClient(self.adb_path)
        current = self.connection_address.text().strip()

        def refresh_and_read_model():
            new_address, output = client.refresh_wireless_address(current)
            try:
                model = client.device_model(new_address)
            except Exception:
                model = ""
            return new_address, model, output

        self._run(refresh_and_read_model, self._on_connected)

    def _on_connected(self, result) -> None:
        if self._closed:
            return
        address, model, output = result
        self._set_busy(False)
        self.connection_address.setText(address)
        self._set_status(f"连接成功：{address}", "ready")
        self.connected.emit(address, model)
        self.accept()

    def _on_raw_failure(self, raw: str) -> None:
        self._raw_error = raw

    def _on_failure(self, message: str) -> None:
        if self._closed:
            return
        self._set_busy(False)
        detail = message
        if getattr(self, "_raw_error", ""):
            detail = f"{message}\n\nADB 原始返回：{self._raw_error}"
        self._set_status(message, "error")
        QMessageBox.warning(self, "ADB 操作失败", detail)
