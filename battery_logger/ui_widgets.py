"""主界面自定义控件：带圆点状态与子标题的数据卡片、定时器、紧凑日志与设备卡片等。"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .ui_theme import current_palette, icon_pixmap, style_pill

# 日志关键字配色（由浅到深，匹配参考图右侧日志的彩色关键字）
_LOG_COLORS = (
    ("ADB 原始返回", "#C20025"),
    ("失败", "#C20025"),
    ("错误", "#C20025"),
    ("断开", "#C20025"),
    ("已连接", "#0E8C5E"),
    ("连接成功", "#0E8C5E"),
    ("已恢复", "#0E8C5E"),
    ("已停止", "#0E8C5E"),
    ("导出成功", "#0E8C5E"),
    ("恢复", "#0E8C5E"),
    ("自动重试", "#C98400"),
    ("提醒", "#C98400"),
    ("到计划时长", "#C98400"),
    ("暂停", "#C98400"),
    ("开始", "#2563EB"),
    ("正在", "#2563EB"),
)


def _escape_html(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace(" ", "&nbsp;")
    )


def log_line_html(message: str) -> str:
    color = None
    for keyword, tone in _LOG_COLORS:
        if keyword in message:
            color = tone
            break
    body = _escape_html(message)
    if color:
        return f'<span style="color:{color};font-weight:600;">{body}</span>'
    return body


def card_frame(object_name: str = "card") -> tuple[QFrame, QVBoxLayout]:
    frame = QFrame()
    frame.setObjectName(object_name)
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(12, 10, 12, 12)
    layout.setSpacing(8)
    return frame, layout


def section_label(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("sectionLabel")
    return label


def accent_title(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("accentTitle")
    label.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
    return label


class StatCard(QFrame):
    """标题 + 状态圆点，大号数值 + 单位，底部说明文字。"""

    def __init__(self, title: str, unit: str = "", caption: str = "", tone: str = "muted", parent=None):
        super().__init__(parent)
        self.setObjectName("statCard")
        self.setMinimumHeight(80)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 9, 12, 9)
        layout.setSpacing(1)

        top = QHBoxLayout()
        top.setSpacing(4)
        self.title_label = QLabel(title)
        self.title_label.setObjectName("statTitle")
        self.dot = QLabel()
        self.dot.setFixedSize(10, 10)
        self._tone = tone
        top.addWidget(self.title_label, 1)
        top.addWidget(self.dot, 0, Qt.AlignTop)
        layout.addLayout(top)
        layout.addSpacing(4)

        value_row = QHBoxLayout()
        value_row.setSpacing(4)
        value_row.setContentsMargins(0, 0, 0, 0)
        self.value_label = QLabel("—")
        self.value_label.setObjectName("statValue")
        self.unit_label = QLabel(unit)
        self.unit_label.setObjectName("statUnit")
        self.unit_label.setAlignment(Qt.AlignLeft | Qt.AlignBottom)
        self.unit_label.setContentsMargins(0, 0, 0, 4)
        value_row.addWidget(self.value_label, 0, Qt.AlignBottom)
        value_row.addWidget(self.unit_label, 0, Qt.AlignBottom)
        value_row.addStretch(1)
        layout.addLayout(value_row)

        self.caption_label = QLabel(caption)
        self.caption_label.setObjectName("statCaption")
        layout.addWidget(self.caption_label)
        self._set_tone(tone)

    def _set_tone(self, tone: str) -> None:
        self._tone = tone
        palette = current_palette()
        dot_color = {
            "green": "#17C27A",
            "red": "#E4002B",
            "accent": palette.accent,
            "blue": "#3B6FE8",
            "amber": "#D99200",
        }.get(tone, "#AEB8C8")
        self.dot.setPixmap(icon_pixmap("dot", dot_color, 10))
        self.value_label.setProperty("tone", tone)
        style = self.value_label.style()
        style.unpolish(self.value_label)
        style.polish(self.value_label)

    def _refresh_theme_palette(self) -> None:
        self._set_tone(self._tone)

    def set_value(self, value: str, caption: str | None = None, tone: str | None = None) -> None:
        self.value_label.setText(value)
        if tone is not None and tone != self._tone:
            self._tone = tone
            self._set_tone(tone)
        if caption is not None:
            self.caption_label.setText(caption)


class HeaderTimer(QFrame):
    """顶栏计时块：上方小字说明，下方等宽大号计时。"""

    def __init__(self, caption: str, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(42)
        self.setStyleSheet("QFrame { background: transparent; border: none; }")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 1, 0, 1)
        layout.setSpacing(3)
        self.caption = QLabel(caption)
        self.caption.setObjectName("headerCap")
        self.value = QLabel("00:00:00")
        self.value.setObjectName("headerTimer")
        layout.addWidget(self.caption)
        layout.addWidget(self.value)

    def set_value(self, text: str) -> None:
        if self.value.text() != text:
            self.value.setText(text)


class HeaderInfo(QFrame):
    """顶栏信息块：上方小字说明，下方数值文字。"""

    def __init__(self, caption: str, value: str = "—", parent=None):
        super().__init__(parent)
        self.setMinimumHeight(40)
        self.setStyleSheet("QFrame { background: transparent; border: none; }")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 1, 0, 1)
        layout.setSpacing(3)
        self.caption = QLabel(caption)
        self.caption.setObjectName("headerCap")
        self.value = QLabel(value)
        self.value.setObjectName("headerValue")
        layout.addWidget(self.caption)
        layout.addWidget(self.value)

    def set_value(self, text: str) -> None:
        if self.value.text() != text:
            self.value.setText(text)


class DeviceCard(QFrame):
    """侧栏设备卡片：图标 + 名称/地址 + 状态胶囊。"""

    def __init__(self, name: str = "尚未连接", sub: str = "等待连接手机", parent=None):
        super().__init__(parent)
        self.setObjectName("deviceCard")
        self.setProperty("state", "idle")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 9, 10, 9)
        layout.setSpacing(9)

        self.icon_holder = QFrame()
        self.icon_holder.setFixedSize(28, 28)
        holder_layout = QVBoxLayout(self.icon_holder)
        holder_layout.setContentsMargins(0, 0, 0, 0)
        self.icon = QLabel()
        self.icon.setAlignment(Qt.AlignCenter)
        holder_layout.addWidget(self.icon)
        layout.addWidget(self.icon_holder)

        text_layout = QVBoxLayout()
        text_layout.setSpacing(0)
        self.name_label = QLabel(name)
        self.name_label.setObjectName("deviceName")
        self.sub_label = QLabel(sub)
        self.sub_label.setObjectName("deviceSub")
        text_layout.addWidget(self.name_label)
        text_layout.addWidget(self.sub_label)
        layout.addLayout(text_layout, 1)

        self.pill = QLabel()
        style_pill(self.pill, "muted", "未连接")
        self.pill.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        layout.addWidget(self.pill, 0, Qt.AlignVCenter)
        self.set_state("idle", "未连接")

    def set_state(self, state: str, pill_text: str) -> None:
        self._state = state
        self._pill_text = pill_text
        self._apply_state_style()

    def _apply_state_style(self) -> None:
        state = self._state
        self.setProperty("state", state)
        style = self.style()
        style.unpolish(self)
        style.polish(self)
        theme_palette = current_palette()
        palette = {
            "ready": ("green", "#E7F8F1", "#12B76A"),
            "linking": ("amber", "#FFF6E3", "#D99200"),
            "error": ("red", "#FDECEF", "#E4002B"),
            "idle": ("muted", theme_palette.muted_surface, "#8A95A8"),
        }
        _, background, icon_color = palette.get(state, palette["idle"])
        self.icon_holder.setStyleSheet(f"QFrame {{ background: {background}; border-radius: 8px; }}")
        self.icon.setPixmap(icon_pixmap("phone", icon_color, 15))
        name_color = {"ready": "#0E8C5E", "error": "#C20025", "linking": "#9A6500"}.get(state, theme_palette.ink)
        self.name_label.setStyleSheet(f"color: {name_color};")
        style_pill(self.pill, palette.get(state, palette["idle"])[0], self._pill_text)
        self.update()

    def _refresh_theme_palette(self) -> None:
        self._apply_state_style()


class LogView(QPlainTextEdit):
    """紧凑等宽日志视图，按关键字着色，最多保留 300 行。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("logOutput")
        self.setReadOnly(True)
        self.setMaximumBlockCount(300)
        self.setFrameShape(QFrame.NoFrame)
        self.setLineWrapMode(QPlainTextEdit.WidgetWidth)

    def append_log(self, message: str) -> None:
        self.appendHtml(f"<div style='line-height:150%;'>{log_line_html(message)}</div>")
        bar = self.verticalScrollBar()
        bar.setValue(bar.maximum())


def field_label(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("fieldLabel")
    return label


def pill_label(state: str = "muted", text: str = "") -> QLabel:
    label = QLabel()
    style_pill(label, state, text)
    label.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
    return label


def divider(vertical: bool = False) -> QFrame:
    line = QFrame()
    line.setObjectName("vDivider")
    if vertical:
        line.setFixedWidth(1)
        line.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
    else:
        line.setFixedHeight(1)
        line.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    return line


def padded(widget: QWidget, left: int, top: int, right: int, bottom: int) -> QWidget:
    holder = QWidget()
    holder.setStyleSheet("background: transparent;")
    layout = QVBoxLayout(holder)
    layout.setContentsMargins(left, top, right, bottom)
    layout.addWidget(widget)
    return holder
