import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication
from battery_logger.main_window import MainWindow


app = QApplication([])
window = MainWindow()
window.show()
app.processEvents()
output = ROOT / "artifacts" / "main_window_native.png"
assert window.grab().save(str(output))
window.close()
app.processEvents()
print(f"Native GUI smoke test passed: {output}")
