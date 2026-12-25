import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


# 依赖 monkeypatch/tmp_path 以确保清理在补丁撤销和临时目录删除之前执行；仅销毁已正常关闭的主窗口。
@pytest.fixture(autouse=True)
def _cleanup_closed_main_windows(monkeypatch, tmp_path):
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    existing_ids = {id(widget) for widget in app.topLevelWidgets()} if app is not None else set()
    yield
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QMainWindow

    app = QApplication.instance()
    if app is None:
        return
    for widget in list(app.topLevelWidgets()):
        if id(widget) in existing_ids or not isinstance(widget, QMainWindow):
            continue
        if not getattr(widget, "_closing", False):
            continue
        try:
            widget.deleteLater()
        except RuntimeError:
            pass
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()
