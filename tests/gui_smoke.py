import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtWidgets import QApplication
from battery_logger.main_window import MainWindow


app = QApplication([])
window = MainWindow()
window.show()
app.processEvents()
assert window.test_type_combo.count() >= 3
assert "3小时通用续航范例" in [window.test_type_combo.itemText(i) for i in range(window.test_type_combo.count())]
assert window.interval_combo.currentData() == 1
assert window.charge_auto_stop_checkbox.isChecked()
assert window.charge_auto_stop_checkbox.isEnabled()
assert window.template_settings_button.text() == "模板设置菜单"
assert window.download_template_action.text() == "下载当前模板"
assert window.edit_template_action.text() == "编辑当前模板"
assert window.delete_template_action.text() == "删除当前模板"
assert window.import_template_action.text() == "导入新模板"
assert window.restore_builtin_action.text() == "恢复内置模板"
assert not hasattr(window, "download_template_button")
assert not hasattr(window, "import_template_button")
assert not window.windowIcon().isNull()
assert "QComboBox::drop-down" in window.styleSheet()
assert (ROOT / "assets" / "icons" / "app.ico").is_file()
assert not window.export_button.isEnabled()
output = ROOT / "artifacts" / "main_window.png"
output.parent.mkdir(parents=True, exist_ok=True)
assert window.grab().save(str(output))
window.test_type_combo.showPopup()
app.processEvents()
popup_output = ROOT / "artifacts" / "template_dropdown.png"
assert window.test_type_combo.view().grab().save(str(popup_output))
window.test_type_combo.hidePopup()
window.close()
app.processEvents()
print(f"GUI smoke test passed: {output}")
