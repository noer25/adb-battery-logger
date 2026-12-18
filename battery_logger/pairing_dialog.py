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

from .adb import ADBClient
from .workers import ADBActionWorker


class PairingDialog(QDialog):
    connected = Signal(str, str)

    def __init__(self, adb_path, parent=None):
        super().__init__(parent)
        self.adb_path = adb_path
        self.worker = None
        self.setWindowTitle("无线 ADB 配对引导")
        self.setMinimumWidth(570)

        guide = QLabel(
            "1. 手机与电脑连接同一个 Wi-Fi。\n"
            "2. 手机打开“开发者选项”→“无线调试”。\n"
            "3. 点击“使用配对码配对设备”，把弹窗中的 IP:端口填入“配对地址”，并输入六位配对码。\n"
            "4. 配对成功后，返回无线调试首页，把“IP 地址和端口”填入“连接地址”。\n\n"
            "注意：配对端口与连接端口通常不同；配对码只使用一次，软件不会保存。"
        )
        guide.setWordWrap(True)

        self.pair_address = QLineEdit()
        self.pair_address.setPlaceholderText("例如 192.168.1.8:37001")
        self.pair_code = QLineEdit()
        self.pair_code.setPlaceholderText("手机弹窗显示的六位配对码")
        self.connection_address = QLineEdit()
        self.connection_address.setPlaceholderText("例如 192.168.1.8:41123")
        self.status = QLabel("请先完成配对；如果手机此前已配对，可直接尝试连接。")
        self.status.setWordWrap(True)

        form = QFormLayout()
        form.addRow("配对地址", self.pair_address)
        form.addRow("配对码", self.pair_code)
        form.addRow("连接地址", self.connection_address)

        self.pair_button = QPushButton("开始配对")
        self.connect_button = QPushButton("连接手机")
        self.pair_button.clicked.connect(self.start_pairing)
        self.connect_button.clicked.connect(self.start_connection)
        buttons = QHBoxLayout()
        buttons.addWidget(self.pair_button)
        buttons.addWidget(self.connect_button)

        layout = QVBoxLayout(self)
        layout.addWidget(guide)
        layout.addLayout(form)
        layout.addLayout(buttons)
        layout.addWidget(self.status)

    def _run(self, action, on_success) -> None:
        self.pair_button.setEnabled(False)
        self.connect_button.setEnabled(False)
        self.status.setText("正在通过 ADB 与手机通信，请稍候……")
        self.worker = ADBActionWorker(action, self)
        self.worker.succeeded.connect(on_success)
        self.worker.failed.connect(self._on_failure)
        self.worker.start()

    def start_pairing(self) -> None:
        client = ADBClient(self.adb_path)
        address = self.pair_address.text()
        code = self.pair_code.text()
        self._run(lambda: client.pair(address, code), self._on_paired)

    def _on_paired(self, output: str) -> None:
        self.pair_button.setEnabled(True)
        self.connect_button.setEnabled(True)
        self.pair_code.clear()
        self.status.setText(f"配对成功。{output}\n请继续填写连接地址并点击“连接手机”。")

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

    def _on_connected(self, result) -> None:
        address, model, output = result
        self.status.setText(f"连接成功。{output}")
        self.connected.emit(address, model)
        self.accept()

    def _on_failure(self, message: str) -> None:
        self.pair_button.setEnabled(True)
        self.connect_button.setEnabled(True)
        self.status.setText(message)
        QMessageBox.warning(self, "ADB 操作失败", message)
