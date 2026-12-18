import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from battery_logger.exporter import export_session
from battery_logger.main_window import MainWindow
from battery_logger.paths import resource_path


if len(sys.argv) != 2:
    raise SystemExit("用法：python tests/device_integration.py 手机IP:连接端口")
serial = sys.argv[1]
app = QApplication([])
window = MainWindow()
window.show()
window.serial = serial
window.address_input.setText(serial)
window.model_input.setText("测试机型")
window.tester_input.setText("真机连接验证")
window.test_type_combo.setCurrentText("3小时游戏续航测试")
window.interval_combo.setCurrentIndex(0)
window.start_test()
if not window.session or not window.session.active:
    raise RuntimeError("测试会话未能启动")


def finish_and_export():
    try:
        if len(window.session.samples) < 2:
            raise RuntimeError("有效采样不足，无法完成界面与导出验收")
        screenshot = ROOT / "artifacts" / "device_live.png"
        window.grab().save(str(screenshot))
        window._finish_session()
        output = ROOT / "artifacts" / "测试机型_真机连接验证_非续航成绩.xlsx"
        export_session(
            window.session,
            output,
            resource_path("assets", "templates", window.session.template_name),
        )
        print(f"真机界面采样数={len(window.session.samples)}")
        print(f"自动备份={window.session.directory}")
        print(f"连接验证工作簿={output}")
        window.close()
        app.quit()
    except Exception as exc:
        print(f"真机完整链路验证失败：{exc}", file=sys.stderr)
        if window.session and window.session.active:
            window._finish_session()
        window.close()
        app.exit(1)


QTimer.singleShot(4000, finish_and_export)
QTimer.singleShot(20000, lambda: app.exit(2))
raise SystemExit(app.exec())
