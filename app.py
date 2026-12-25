import sys

from PySide6.QtCore import QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QMessageBox

from battery_logger.adb import find_adb
from battery_logger.main_window import MainWindow
from battery_logger.paths import resource_path
from battery_logger.settings import SettingsStore
from battery_logger.templates import TemplateManager
from battery_logger.ui_theme import apply_application_theme


def main() -> int:
    app = QApplication(sys.argv)
    apply_application_theme(app, SettingsStore().load().get("theme", "RED"))
    app.setApplicationName("ADB 电量记录仪")
    app.setOrganizationName("BatteryLogger")
    app.setWindowIcon(QIcon(str(resource_path("assets", "icons", "app.png"))))
    smoke_test = "--smoke-test" in sys.argv
    if smoke_test:
        try:
            find_adb()
            for config in TemplateManager().list_templates():
                if not config.path.exists():
                    raise FileNotFoundError(f"缺少模板：{config.path}")
        except Exception as exc:
            QMessageBox.critical(None, "组件自检失败", str(exc))
            return 2
    window = MainWindow()
    window.show()
    if smoke_test:
        QTimer.singleShot(1200, window.close)
        QTimer.singleShot(1800, app.quit)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
