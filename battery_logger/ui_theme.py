"""统一界面主题：RED／BLUE 全局调色板、样式表、矢量图标与自定义控件。"""

from __future__ import annotations

from dataclasses import dataclass, fields
from string import Template

from PySide6.QtCore import QObject, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QIcon,
    QPainter,
    QPainterPath,
    QPalette,
    QPen,
    QPixmap,
    QPolygonF,
)
from PySide6.QtWidgets import QApplication, QCheckBox, QLabel, QSizePolicy, QWidget

from .paths import resource_path

# ---------- 调色板 ----------
# 兼容原有常量导入；动态界面配色请使用 current_palette() / get_palette()。
RED = "#E4002B"
RED_HOVER = "#C80026"
RED_PRESSED = "#AD0020"
RED_SOFT = "#FDECEF"
RED_BORDER = "#F4C4CD"
GREEN = "#0F9F6B"
GREEN_SOFT = "#E7F8F1"
GREEN_BORDER = "#BCEAD9"
BLUE = "#3B6FE8"
BLUE_SOFT = "#EDF3FF"
BLUE_BORDER = "#C5D7FB"
AMBER = "#C98400"
AMBER_SOFT = "#FFF6E3"
AMBER_BORDER = "#F5DBA6"
INK = "#1B2437"
TEXT = "#2B3648"
SECONDARY = "#667085"
MUTED = "#98A2B3"
BORDER = "#E6EAF1"
BORDER_SOFT = "#EDF0F6"
SURFACE = "#FFFFFF"
SURFACE_SOFT = "#F7F9FC"
APP_BG = "#F3F5F9"
PAGE_BG = APP_BG
SIDEBAR_BG = "#F8FAFD"

DANGER = "#D00026"
DANGER_TEXT = "#C20025"
DANGER_SOFT = "#FDECEF"
DANGER_BORDER = "#F4C4CD"

DEFAULT_THEME = "RED"
THEME_NAMES = ("RED", "BLUE")

FONT_FAMILY = '"Microsoft YaHei UI", "Segoe UI"'


@dataclass(frozen=True)
class ThemePalette:
    name: str
    accent: str
    accent_hover: str
    accent_pressed: str
    accent_soft: str
    accent_border: str
    accent_alt: str
    accent_text: str
    accent_deep_text: str
    accent_pill_text: str
    accent_value: str
    accent_disabled: str
    start_disabled: str
    accent_disabled_text: str
    accent_selection: str
    accent_log_selection: str
    export_border: str
    export_hover_bg: str
    link_hover: str
    app_bg: str
    surface: str
    surface_soft: str
    header_bg: str
    sidebar_bg: str
    ink: str
    text: str
    secondary: str
    muted: str
    border: str
    border_soft: str
    dark_bg: str
    dark_hover: str
    dark_pressed: str
    input_border: str
    input_hover_border: str
    button_bg: str
    button_hover_bg: str
    button_pressed_bg: str
    button_border: str
    button_hover_border: str
    ghost_border: str
    ghost_hover_bg: str
    ghost_hover_border: str
    disabled_bg: str
    disabled_button_bg: str
    toggle_border: str
    toggle_disabled_bg: str
    toggle_disabled_border: str
    toggle_track_off: str
    axis_line: str
    axis_tick: str
    chart_speed: str
    chart_label: str
    muted_surface: str
    pill_bg: str
    pill_text: str
    pill_border: str
    stat_value: str
    header_value: str
    table_row_border: str
    hover_border: str
    tab_hover_border: str
    window_hover_bg: str
    window_hover_border: str


_RED_PALETTE = ThemePalette(
    name="RED",
    accent=RED,
    accent_hover=RED_HOVER,
    accent_pressed=RED_PRESSED,
    accent_soft=RED_SOFT,
    accent_border=RED_BORDER,
    accent_alt=RED,
    accent_text="#D90026",
    accent_deep_text="#C20025",
    accent_pill_text="#D00027",
    accent_value="#D00026",
    accent_disabled="#F3B8C2",
    start_disabled="#F4BDC6",
    accent_disabled_text="#FFF5F6",
    accent_selection="#FDF0F2",
    accent_log_selection="#FCE0E5",
    export_border="#E9D2D7",
    export_hover_bg="#FFF5F6",
    link_hover="#A8001D",
    app_bg=APP_BG,
    surface=SURFACE,
    surface_soft=SURFACE_SOFT,
    header_bg="#F7F9FC",
    sidebar_bg=SIDEBAR_BG,
    ink=INK,
    text=TEXT,
    secondary=SECONDARY,
    muted=MUTED,
    border=BORDER,
    border_soft=BORDER_SOFT,
    dark_bg="#1B2437",
    dark_hover="#2C3850",
    dark_pressed="#121A2A",
    input_border="#DCE2EC",
    input_hover_border="#C4CDDB",
    button_bg="#F2F5F9",
    button_hover_bg="#E8EDF5",
    button_pressed_bg="#DEE5EF",
    button_border="#E0E6EF",
    button_hover_border="#D3DBE8",
    ghost_border="#DDE3EC",
    ghost_hover_bg="#F5F8FC",
    ghost_hover_border="#C9D2E1",
    disabled_bg="#F3F5F9",
    disabled_button_bg="#F5F7FA",
    toggle_border="#E4E9F1",
    toggle_disabled_bg="#F5F7FA",
    toggle_disabled_border="#EDF0F5",
    toggle_track_off="#D5DDE9",
    axis_line="#C9D1DE",
    axis_tick="#D5DCE8",
    chart_speed=BLUE,
    chart_label="#4F5B7A",
    muted_surface="#F0F3F8",
    pill_bg="#EEF1F6",
    pill_text="#7A8599",
    pill_border="#E4E9F0",
    stat_value="#16203A",
    header_value="#26324A",
    table_row_border="#F1F4F8",
    hover_border="#D6DDE9",
    tab_hover_border="#D9DFEA",
    window_hover_bg="#EEF2F8",
    window_hover_border="#E0E6F0",
)

# BLUE 以参考色板 #6366F1 / #818CF8 / #E0E7FF / #F8FAFC / #1E293B 为核心，
# 交互深色与边框由同一靛蓝、石板灰色系派生；红绿橙仍保留为状态语义色。
_BLUE_PALETTE = ThemePalette(
    name="BLUE",
    accent="#6366F1",
    accent_hover="#4F46E5",
    accent_pressed="#4338CA",
    accent_soft="#E0E7FF",
    accent_border="#C7D2FE",
    accent_alt="#818CF8",
    accent_text="#4F46E5",
    accent_deep_text="#4F46E5",
    accent_pill_text="#4F46E5",
    accent_value="#4F46E5",
    accent_disabled="#C7D2FE",
    start_disabled="#C7D2FE",
    accent_disabled_text="#FFFFFF",
    accent_selection="#EEF2FF",
    accent_log_selection="#E0E7FF",
    export_border="#E0E7FF",
    export_hover_bg="#EEF2FF",
    link_hover="#4338CA",
    app_bg="#F8FAFC",
    surface="#FFFFFF",
    surface_soft="#F1F5F9",
    header_bg="#F8FAFC",
    sidebar_bg="#F8FAFC",
    ink="#1E293B",
    text="#334155",
    secondary="#64748B",
    muted="#94A3B8",
    border="#E2E8F0",
    border_soft="#E2E8F0",
    dark_bg="#1E293B",
    dark_hover="#334155",
    dark_pressed="#0F172A",
    input_border="#E2E8F0",
    input_hover_border="#CBD5E1",
    button_bg="#F8FAFC",
    button_hover_bg="#F1F5F9",
    button_pressed_bg="#E2E8F0",
    button_border="#E2E8F0",
    button_hover_border="#CBD5E1",
    ghost_border="#E2E8F0",
    ghost_hover_bg="#F8FAFC",
    ghost_hover_border="#CBD5E1",
    disabled_bg="#F1F5F9",
    disabled_button_bg="#F8FAFC",
    toggle_border="#E2E8F0",
    toggle_disabled_bg="#F8FAFC",
    toggle_disabled_border="#E2E8F0",
    toggle_track_off="#CBD5E1",
    axis_line="#CBD5E1",
    axis_tick="#CBD5E1",
    chart_speed="#818CF8",
    chart_label="#475569",
    muted_surface="#F1F5F9",
    pill_bg="#F1F5F9",
    pill_text="#64748B",
    pill_border="#E2E8F0",
    stat_value="#1E293B",
    header_value="#1E293B",
    table_row_border="#F1F5F9",
    hover_border="#CBD5E1",
    tab_hover_border="#CBD5E1",
    window_hover_bg="#F1F5F9",
    window_hover_border="#E2E8F0",
)

THEMES: dict[str, ThemePalette] = {
    "RED": _RED_PALETTE,
    "BLUE": _BLUE_PALETTE,
}
_ACTIVE_THEME = DEFAULT_THEME


class _ThemeSignalBus(QObject):
    themeChanged = Signal(str)


_THEME_BUS: _ThemeSignalBus | None = None


def theme_signals() -> _ThemeSignalBus:
    global _THEME_BUS
    if _THEME_BUS is None:
        _THEME_BUS = _ThemeSignalBus()
    return _THEME_BUS


def normalize_theme(theme: object) -> str:
    if isinstance(theme, str):
        candidate = theme.strip().upper()
        if candidate in THEMES:
            return candidate
    return DEFAULT_THEME


def current_theme() -> str:
    return _ACTIVE_THEME


def get_palette(theme: str | None = None) -> ThemePalette:
    return THEMES[_ACTIVE_THEME if theme is None else normalize_theme(theme)]


def current_palette() -> ThemePalette:
    return THEMES[_ACTIVE_THEME]


def resolve_color(color: str | None, theme: str | None = None) -> str:
    palette = get_palette(theme)
    if color is None:
        return palette.secondary
    if color.startswith("@"):
        role = color[1:]
        if role in ThemePalette.__dataclass_fields__:
            return str(getattr(palette, role))
        semantic_roles = {
            "danger": DANGER,
            "danger_text": DANGER_TEXT,
            "success": GREEN,
            "warning": AMBER,
            "info": BLUE,
            "white": "#FFFFFF",
        }
        return semantic_roles.get(role, palette.secondary)
    return color


def _application_palette(palette: ThemePalette) -> QPalette:
    qt_palette = QPalette()
    qt_palette.setColor(QPalette.ColorRole.Window, QColor(palette.app_bg))
    qt_palette.setColor(QPalette.ColorRole.WindowText, QColor(palette.ink))
    qt_palette.setColor(QPalette.ColorRole.Base, QColor(palette.surface))
    qt_palette.setColor(QPalette.ColorRole.AlternateBase, QColor(palette.surface_soft))
    qt_palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(palette.dark_bg))
    qt_palette.setColor(QPalette.ColorRole.ToolTipText, QColor("#FFFFFF"))
    qt_palette.setColor(QPalette.ColorRole.Text, QColor(palette.text))
    qt_palette.setColor(QPalette.ColorRole.Button, QColor(palette.button_bg))
    qt_palette.setColor(QPalette.ColorRole.ButtonText, QColor(palette.ink))
    qt_palette.setColor(QPalette.ColorRole.BrightText, QColor("#FFFFFF"))
    qt_palette.setColor(QPalette.ColorRole.Highlight, QColor(palette.accent))
    qt_palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#FFFFFF"))
    qt_palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(palette.muted))
    qt_palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, QColor(palette.muted))
    qt_palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor(palette.muted))
    qt_palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor(palette.muted))
    return qt_palette


# ---------- 图标 ----------
def _paint_icon(painter: QPainter, name: str, color: str, size: float) -> None:
    painter.save()
    painter.scale(size / 24.0, size / 24.0)
    pen = QPen(QColor(color))
    pen.setWidthF(1.9)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.NoBrush)
    fill = QColor(color)

    if name == "play":
        painter.setPen(Qt.NoPen)
        painter.setBrush(fill)
        painter.drawPolygon(QPolygonF([QPointF(8, 5), QPointF(19.5, 12), QPointF(8, 19)]))
    elif name == "stop":
        painter.setPen(Qt.NoPen)
        painter.setBrush(fill)
        painter.drawRoundedRect(QRectF(7, 7, 10, 10), 1.8, 1.8)
    elif name == "bolt":
        painter.setPen(Qt.NoPen)
        painter.setBrush(fill)
        painter.drawPolygon(QPolygonF([
            QPointF(13.2, 2.5), QPointF(5.4, 13.6), QPointF(10.9, 13.6),
            QPointF(9.8, 21.5), QPointF(18.6, 10.4), QPointF(13.0, 10.4),
        ]))
    elif name == "next":
        painter.setPen(Qt.NoPen)
        painter.setBrush(fill)
        painter.drawPolygon(QPolygonF([QPointF(5.5, 5.5), QPointF(14.5, 12), QPointF(5.5, 18.5)]))
        painter.drawRoundedRect(QRectF(16, 5.5, 2.6, 13), 1.0, 1.0)
    elif name == "flag":
        painter.setPen(Qt.NoPen)
        painter.setBrush(fill)
        painter.drawPolygon(QPolygonF([
            QPointF(6.5, 4.5), QPointF(19, 4.5), QPointF(16.3, 9),
            QPointF(19, 13.5), QPointF(6.5, 13.5),
        ]))
        painter.setBrush(Qt.NoBrush)
        painter.setPen(pen)
        painter.drawLine(QPointF(6.5, 4.5), QPointF(6.5, 20))
    elif name == "plus":
        painter.drawLine(QPointF(12, 5), QPointF(12, 19))
        painter.drawLine(QPointF(5, 12), QPointF(19, 12))
    elif name == "download":
        painter.drawLine(QPointF(12, 4), QPointF(12, 15))
        painter.drawPolyline(QPolygonF([QPointF(7.5, 10.6), QPointF(12, 15), QPointF(16.5, 10.6)]))
        painter.drawPolyline(QPolygonF([
            QPointF(5, 16.5), QPointF(5, 19.5), QPointF(19, 19.5), QPointF(19, 16.5),
        ]))
    elif name == "sliders":
        for y, knob in ((6.5, 9.0), (12.0, 15.5), (17.5, 7.5)):
            painter.drawLine(QPointF(4, y), QPointF(20, y))
            painter.setPen(Qt.NoPen)
            painter.setBrush(fill)
            painter.drawEllipse(QPointF(knob, y), 2.4, 2.4)
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
    elif name == "phone":
        painter.drawRoundedRect(QRectF(7, 2.8, 10, 18.4), 2.4, 2.4)
        painter.drawLine(QPointF(10.6, 18), QPointF(13.4, 18))
    elif name == "link":
        painter.save()
        painter.translate(12, 12)
        painter.rotate(-40)
        painter.translate(-12, -12)
        painter.drawRoundedRect(QRectF(3, 8.6, 10.6, 6.8), 3.4, 3.4)
        painter.drawRoundedRect(QRectF(10.4, 8.6, 10.6, 6.8), 3.4, 3.4)
        painter.drawLine(QPointF(8.8, 12), QPointF(15.2, 12))
        painter.restore()
    elif name == "refresh":
        painter.drawArc(QRectF(4.5, 4.5, 15, 15), 55 * 16, 285 * 16)
        painter.drawPolyline(QPolygonF([
            QPointF(13.0, 4.6), QPointF(16.6, 6.0), QPointF(17.2, 2.5),
        ]))
    elif name == "terminal":
        painter.drawPolyline(QPolygonF([QPointF(5, 7), QPointF(10.2, 12), QPointF(5, 17)]))
        painter.drawLine(QPointF(12.4, 17), QPointF(19.2, 17))
    elif name == "clock":
        painter.drawEllipse(QRectF(4.2, 4.2, 15.6, 15.6))
        painter.drawPolyline(QPolygonF([
            QPointF(12, 7.8), QPointF(12, 12.2), QPointF(15.4, 14.2),
        ]))
    elif name == "battery":
        painter.drawRoundedRect(QRectF(2.6, 7.8, 16.6, 8.8), 2.2, 2.2)
        painter.setPen(Qt.NoPen)
        painter.setBrush(fill)
        painter.drawRoundedRect(QRectF(20.2, 10.2, 1.9, 4.0), 0.8, 0.8)
        painter.drawRoundedRect(QRectF(5.2, 10.4, 7.2, 3.6), 1.0, 1.0)
    elif name == "power":
        painter.drawArc(QRectF(4, 5.2, 16, 16), 122 * 16, 296 * 16)
        painter.drawLine(QPointF(12, 3.2), QPointF(12, 11.2))
    elif name == "thermometer":
        painter.drawRoundedRect(QRectF(9.8, 3, 4.4, 13.6), 2.2, 2.2)
        painter.setPen(Qt.NoPen)
        painter.setBrush(fill)
        painter.drawEllipse(QPointF(12, 18.4), 3.4, 3.4)
        painter.setPen(pen)
        painter.drawLine(QPointF(12, 8), QPointF(12, 17))
    elif name == "info":
        painter.drawEllipse(QRectF(3.8, 3.8, 16.4, 16.4))
        painter.drawLine(QPointF(12, 11), QPointF(12, 16.6))
        painter.setPen(Qt.NoPen)
        painter.setBrush(fill)
        painter.drawEllipse(QPointF(12, 7.8), 1.25, 1.25)
    elif name == "chevron-down":
        painter.drawPolyline(QPolygonF([QPointF(6, 9), QPointF(12, 15), QPointF(18, 9)]))
    elif name == "chevron-right":
        painter.drawPolyline(QPolygonF([QPointF(9, 6), QPointF(15, 12), QPointF(9, 18)]))
    elif name == "check":
        painter.setPen(QPen(QColor(color), 2.4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.drawPolyline(QPolygonF([QPointF(5, 12.6), QPointF(10, 17.4), QPointF(19, 7.2)]))
    elif name == "trash":
        painter.drawLine(QPointF(5, 7), QPointF(19, 7))
        painter.drawPolyline(QPolygonF([
            QPointF(7, 7), QPointF(8.1, 19.4), QPointF(15.9, 19.4), QPointF(17, 7),
        ]))
        painter.drawPolyline(QPolygonF([
            QPointF(9.8, 7), QPointF(9.8, 4.4), QPointF(14.2, 4.4), QPointF(14.2, 7),
        ]))
        painter.drawLine(QPointF(10.4, 10.6), QPointF(10.4, 16.2))
        painter.drawLine(QPointF(13.6, 10.6), QPointF(13.6, 16.2))
    elif name == "wifi":
        painter.drawArc(QRectF(8.4, 13.6, 7.2, 7.2), 45 * 16, 90 * 16)
        painter.drawArc(QRectF(4.6, 9.8, 14.8, 14.8), 45 * 16, 90 * 16)
        painter.drawArc(QRectF(0.8, 6.0, 22.4, 22.4), 45 * 16, 90 * 16)
        painter.setPen(Qt.NoPen)
        painter.setBrush(fill)
        painter.drawEllipse(QPointF(12, 18.2), 1.5, 1.5)
    elif name == "win-min":
        painter.drawLine(QPointF(5, 12), QPointF(19, 12))
    elif name == "win-max":
        painter.drawRect(QRectF(5, 5, 14, 14))
    elif name == "win-restore":
        painter.drawRect(QRectF(4, 8, 11, 12))
        painter.drawPolyline(QPolygonF([
            QPointF(15, 8), QPointF(15, 4), QPointF(20, 4), QPointF(20, 16), QPointF(15, 16),
        ]))
    elif name == "win-close":
        painter.drawLine(QPointF(6, 6), QPointF(18, 18))
        painter.drawLine(QPointF(18, 6), QPointF(6, 18))
    elif name == "dot":
        painter.setPen(Qt.NoPen)
        painter.setBrush(fill)
        painter.drawEllipse(QPointF(12, 12), 6, 6)
    else:
        painter.drawEllipse(QRectF(5, 5, 14, 14))

    painter.restore()


_PIXMAP_CACHE: dict[tuple[str, str, int, float], QPixmap] = {}


def icon_pixmap(name: str, color: str | None = None, size: int = 16, dpr: float = 2.0) -> QPixmap:
    resolved = resolve_color(color)
    key = (name, resolved, size, dpr)
    cached = _PIXMAP_CACHE.get(key)
    if cached is not None:
        return cached
    pixmap = QPixmap(int(round(size * dpr)), int(round(size * dpr)))
    pixmap.setDevicePixelRatio(dpr)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing, True)
    _paint_icon(painter, name, resolved, float(size))
    painter.end()
    _PIXMAP_CACHE[key] = pixmap
    return pixmap


def icon(name: str, color: str | None = None, size: int = 16) -> QIcon:
    return QIcon(icon_pixmap(name, color, size))


def icon_label(name: str, color: str | None = None, size: int = 16) -> QLabel:
    label = QLabel()
    label.setObjectName("iconGlyph")
    label.setFixedSize(size, size)
    label.setAlignment(Qt.AlignCenter)
    label.setPixmap(icon_pixmap(name, color, size))
    label._icon_label_spec = (name, color, size)
    return label


def set_bound_icon(target, name: str, color: str | None = None, size: int = 16) -> None:
    target.setIcon(icon(name, color, size))
    target._icon_button_spec = (name, color, size)


def theme_swatch_icon(theme: str, size: int = 14, dpr: float = 2.0) -> QIcon:
    palette = get_palette(normalize_theme(theme))
    pixmap = QPixmap(int(round(size * dpr)), int(round(size * dpr)))
    pixmap.setDevicePixelRatio(dpr)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setPen(QPen(QColor(palette.accent_border), 1.0))
    painter.setBrush(QColor(palette.accent))
    painter.drawEllipse(QRectF(1.5, 1.5, size - 3.0, size - 3.0))
    painter.end()
    return QIcon(pixmap)


def refresh_theme_widgets(app: QApplication | None = None, root: QWidget | None = None) -> None:
    app = app or QApplication.instance()
    if app is None:
        return
    targets: list[QWidget] = []
    if root is not None:
        targets.extend([root, *root.findChildren(QWidget)])
    else:
        for top_level in app.topLevelWidgets():
            if not top_level.isVisible() or getattr(top_level, "_handles_theme_descendants", False):
                continue
            targets.append(top_level)
            targets.extend(top_level.findChildren(QWidget))
    for widget in targets:
        handled = False
        label_spec = getattr(widget, "_icon_label_spec", None)
        if label_spec is not None and isinstance(widget, QLabel):
            name, color, size = label_spec
            widget.setPixmap(icon_pixmap(name, color, size))
            handled = True
        button_spec = getattr(widget, "_icon_button_spec", None)
        if button_spec is not None and hasattr(widget, "setIcon"):
            name, color, size = button_spec
            widget.setIcon(icon(name, color, size))
            handled = True
        refresh = getattr(widget, "_refresh_theme_palette", None)
        if callable(refresh):
            refresh()
            handled = True
        if handled:
            widget.update()


def legend_dash(color: str, width: int = 14) -> QFrame:
    from PySide6.QtWidgets import QFrame

    dash = QFrame()
    dash.setFixedSize(width, 3)
    dash.setStyleSheet(
        f"background: {color}; border: none; border-radius: 1px;"
    )
    return dash


# ---------- 自定义控件 ----------
class StatusLabel(QLabel):
    """带 textChanged 信号的 QLabel，便于状态指示随文案自动刷新。"""

    textChanged = Signal(str)

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)

    def setText(self, text: str) -> None:  # noqa: N802 (Qt 命名风格)
        super().setText(text)
        self.textChanged.emit(text)


class ToggleCheckBox(QCheckBox):
    """右侧带主题色滑动开关的复选项，文字自动换行并带浅色卡片底。"""

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        self._switch_w = 32
        self._switch_h = 17
        self._gap = 10
        self._pad_x = 10
        self._pad_y = 7

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        available = max(60, width - self._pad_x * 2 - self._switch_w - self._gap)
        rect = self.fontMetrics().boundingRect(
            0, 0, available, 400, Qt.TextWordWrap | Qt.AlignLeft, self.text()
        )
        content = max(self._switch_h, rect.height())
        return content + self._pad_y * 2

    def sizeHint(self) -> QSize:  # noqa: N802
        width = self.width() if self.width() > 80 else 230
        return QSize(width, self.heightForWidth(width))

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(self._pad_x * 2 + self._switch_w + self._gap + 40, self.heightForWidth(120))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self.setMinimumHeight(self.heightForWidth(self.width()))

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        enabled = self.isEnabled()
        palette = current_palette()

        if enabled:
            background = QColor(palette.surface)
            border = QColor(palette.toggle_border)
        else:
            background = QColor(palette.toggle_disabled_bg)
            border = QColor(palette.toggle_disabled_border)
        painter.setPen(QPen(border, 1))
        painter.setBrush(background)
        painter.drawRoundedRect(rect, 9, 9)

        text_rect = QRectF(
            rect.left() + self._pad_x,
            rect.top() + self._pad_y,
            rect.width() - self._pad_x * 2 - self._switch_w - self._gap,
            rect.height() - self._pad_y * 2,
        )
        painter.setPen(QColor(palette.text if enabled else palette.muted))
        painter.setFont(self.font())
        painter.drawText(text_rect, Qt.TextWordWrap | Qt.AlignLeft | Qt.AlignVCenter, self.text())

        track = QRectF(
            rect.right() - self._pad_x - self._switch_w,
            rect.center().y() - self._switch_h / 2,
            self._switch_w,
            self._switch_h,
        )
        if self.isChecked():
            track_color = QColor(palette.accent if enabled else palette.accent_disabled)
        else:
            track_color = QColor(palette.toggle_track_off if enabled else palette.toggle_disabled_border)
        painter.setPen(Qt.NoPen)
        painter.setBrush(track_color)
        painter.drawRoundedRect(track, track.height() / 2, track.height() / 2)

        knob_d = track.height() - 4
        knob_x = track.right() - knob_d - 2 if self.isChecked() else track.left() + 2
        painter.setBrush(QColor("#FFFFFF" if enabled else "#FAFBFC"))
        painter.drawEllipse(QRectF(knob_x, track.top() + 2, knob_d, knob_d))

        if self.hasFocus() and enabled:
            painter.setPen(QPen(QColor(palette.accent), 1.2))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(rect, 9, 9)
        painter.end()


# ---------- 动态样式辅助 ----------
def _repolish(widget: QWidget) -> None:
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()


def set_property(widget: QWidget, name: str, value) -> None:
    if widget.property(name) == value:
        return
    widget.setProperty(name, value)
    _repolish(widget)


def style_pill(label: QLabel, state: str = "muted", text: str | None = None) -> None:
    label.setProperty("pill", True)
    label.setAlignment(Qt.AlignCenter)
    if text is not None:
        label.setText(text)
    label.setProperty("state", state)
    _repolish(label)


def set_pill(label: QLabel, text: str, state: str) -> None:
    changed = label.text() != text
    state_changed = label.property("state") != state
    if changed:
        label.setText(text)
    if state_changed or changed:
        label.setProperty("state", state)
        _repolish(label)


# ---------- 样式表 ----------
_QSS = Template(
    r"""
QWidget {
    color: $ink;
    font-family: $font;
    font-size: 12px;
}
QMainWindow, QDialog { background: $app_bg; }
QWidget#appRoot { background: $app_bg; }
QWidget#rightPanel { background: $app_bg; }
QLabel#iconGlyph { background: transparent; border: none; }

QFrame#topBar { background: $surface; border: none; border-bottom: 1px solid $border; }
QLabel#brandTitle { font-size: 15px; font-weight: 700; color: $ink; }
QLabel#brandBadge {
    background: $accent_soft; color: $accent_text; border: 1px solid $accent_border;
    border-radius: 6px; padding: 2px 8px; font-size: 9px; font-weight: 700;
}
QTabBar#modeTabs {
    background: transparent; border: none; border-radius: 0;
}
QTabBar#modeTabs::tab {
    background: transparent; color: $secondary; border: none; border-bottom: 2px solid transparent;
    padding: 6px 14px 6px 14px; margin: 0px 2px;
    font-size: 13px; font-weight: 600;
}
QTabBar#modeTabs::tab:hover:!selected { color: $ink; border-bottom: 2px solid $tab_hover_border; }
QTabBar#modeTabs::tab:selected { color: $accent; border-bottom: 2px solid $accent; }
QFrame#deviceChip { background: $surface; border: 1px solid $border; border-radius: 14px; }
QLabel#deviceChipText { color: #3A465C; font-size: 11px; font-weight: 600; background: transparent; }

QLabel#themeLabel { color: $secondary; font-size: 11px; font-weight: 600; background: transparent; }
QComboBox#themeCombo {
    font-weight: 700; background: $surface; border: 1px solid $input_border;
    padding: 4px 22px 4px 10px;
}
QComboBox#themeCombo::drop-down { width: 22px; }
QComboBox#themeCombo:hover { border-color: $accent_border; }

QScrollArea#sideScroll {
    background: $sidebar_bg; border: none;
}
QWidget#sidePanel { background: $sidebar_bg; }
QFrame#sideFooter {
    background: $sidebar_bg; border: none; border-top: 1px solid $border; border-right: 1px solid $border;
}
QScrollArea#sideScroll { border-right: 1px solid $border; }
QScrollArea#sideScroll QLineEdit, QScrollArea#sideScroll QComboBox {
    padding: 3px 8px; min-height: 16px; font-size: 11px;
}
QScrollArea#sideScroll QComboBox { padding: 3px 24px 3px 8px; }
QScrollArea#sideScroll QComboBox::drop-down { width: 22px; }
QScrollArea#sideScroll QPushButton {
    padding: 4px 10px; font-size: 11px;
}
QScrollArea#sideScroll QLabel#statusBox { padding: 4px 7px; font-size: 10px; }
QPushButton#sideGhostButton { background: $surface; border: 1px solid $ghost_border; color: #4A566B; padding: 4px 10px; font-size: 11px; }
QPushButton#sideGhostButton:hover { background: $ghost_hover_bg; border-color: $ghost_hover_border; color: $ink; }
QPushButton#sideDarkButton { background: $dark_bg; border: 1px solid $dark_bg; color: #FFFFFF; padding: 4px 10px; font-size: 11px; }
QPushButton#sideDarkButton:hover { background: $dark_hover; border-color: $dark_hover; }
QPushButton#sideMenuButton { padding-right: 28px; text-align: left; padding: 4px 10px; padding-right: 28px; font-size: 11px; }
QScrollArea#centerScroll { background: transparent; border: none; }
QWidget#centerContent { background: transparent; }
QFrame#logPanel { background: $sidebar_bg; border: none; border-left: 1px solid $border; }

QFrame#card { background: $surface; border: 1px solid $border; border-radius: 12px; }
QFrame#softCard { background: $surface_soft; border: 1px solid $border_soft; border-radius: 9px; }
QFrame#statCard { background: $surface; border: 1px solid $border; border-radius: 12px; }
QFrame#statCard:hover { border-color: $hover_border; }
QFrame#tableWrap { background: $surface; border: 1px solid $border_soft; border-radius: 9px; }
QFrame#deviceCard { background: $surface; border: 1px solid $border; border-radius: 10px; }
QFrame#deviceCard[state="ready"] { background: #F4FBF8; border: 1px solid #A9E2CC; }
QFrame#deviceCard[state="linking"] { background: #FFFBF2; border: 1px solid #F3D9A4; }
QFrame#deviceCard[state="error"] { background: #FFF7F8; border: 1px solid $danger_border; }
QFrame#vDivider { background: $border_soft; border: none; }

QLabel#sectionLabel { font-size: 10px; font-weight: 700; color: #8791A3; background: transparent; }
QLabel#accentTitle {
    font-size: 13px; font-weight: 700; color: $ink;
    border: none; border-bottom: 2px solid $accent; padding: 0px 0px 4px 0px;
    background: transparent;
}
QLabel#cardSub { font-size: 9px; font-weight: 600; color: $muted_text; background: transparent; }
QLabel#cardTitle { font-size: 12px; font-weight: 700; color: $ink; background: transparent; }
QLabel#mutedText { font-size: 10px; color: #8791A3; background: transparent; }
QLabel#fieldLabel { font-size: 10px; font-weight: 600; color: #768195; background: transparent; }
QLabel#statusText { font-size: 10px; color: #808B9E; background: transparent; border: none; padding: 0px; }
QLabel#statusBox {
    background: $surface_soft; border: 1px solid $border_soft; border-radius: 8px;
    padding: 8px; color: #4B576C; font-size: 11px;
}
QLabel#statusBox[tone="ready"] { background: #F1FAF6; border-color: #C5EBDB; color: #23785A; }
QLabel#statusBox[tone="linking"] { background: #FFFAF0; border-color: #F3D9A4; color: #8F6200; }
QLabel#statusBox[tone="error"] { background: #FFF4F5; border-color: $danger_border; color: $danger_text; }
QLabel#deviceName { font-size: 12px; font-weight: 700; color: $ink; background: transparent; }
QLabel#deviceSub { font-size: 10px; color: #8A95A8; background: transparent; }
QLabel#statTitle { font-size: 10px; font-weight: 600; color: #6B768B; background: transparent; }
QLabel#statValue { font-size: 22px; font-weight: 700; color: $stat_value; background: transparent; }
QLabel#statValue[tone="accent"] { color: $accent_value; }
QLabel#statValue[tone="green"] { color: #0E8C5E; }
QLabel#statValue[tone="red"] { color: #D00026; }
QLabel#statValue[tone="amber"] { color: #B07400; }
QLabel#statValue[tone="blue"] { color: #2A5BD0; }
QLabel#statUnit { font-size: 11px; font-weight: 600; color: #7C879B; background: transparent; }
QLabel#statCaption { font-size: 9px; color: $muted_text; background: transparent; }
QLabel#headerCap { font-size: 9px; font-weight: 600; color: $muted_text; background: transparent; }
QLabel#headerCap[tone="green"] { color: #0E8C5E; }
QLabel#headerCap[tone="amber"] { color: #B07400; }
QLabel#headerTimer {
    font-size: 17px; font-weight: 700; color: $stat_value;
    font-family: "Cascadia Mono", "Consolas", monospace; background: transparent;
}
QLabel#headerValue { font-size: 12px; font-weight: 700; color: $header_value; background: transparent; }
QLabel#legendText { font-size: 10px; color: #6B768B; background: transparent; }
QLabel#dialogTitle { font-size: 17px; font-weight: 700; color: $ink; background: transparent; }
QLabel#dialogSub { font-size: 9px; font-weight: 600; color: $muted_text; background: transparent; }
QLabel#footerText { font-size: 10px; color: #808B9E; background: transparent; }

QLabel[pill="true"] {
    border-radius: 9px; padding: 2px 8px; font-size: 9px; font-weight: 700;
    background: $pill_bg; color: $pill_text; border: 1px solid $pill_border;
}
QLabel[pill="true"][state="accent"] { background: $accent_soft; color: $accent_pill_text; border-color: $accent_border; }
QLabel[pill="true"][state="red"] { background: $danger_soft; color: #D00027; border-color: $danger_border; }
QLabel[pill="true"][state="green"] { background: $green_soft; color: #0E8C5E; border-color: $green_border; }
QLabel[pill="true"][state="blue"] { background: $blue_soft; color: #2A5BD0; border-color: $blue_border; }
QLabel[pill="true"][state="amber"] { background: $amber_soft; color: #A56A00; border-color: $amber_border; }
QLabel[pill="true"][state="muted"] { background: $pill_bg; color: $pill_text; border-color: $pill_border; }

QLineEdit, QComboBox {
    background: $surface; border: 1px solid $input_border; border-radius: 8px;
    padding: 5px 10px; min-height: 20px; color: $ink;
    selection-background-color: $accent_soft; selection-color: $ink;
}
QLineEdit:hover, QComboBox:hover { border-color: $input_hover_border; }
QLineEdit:focus, QComboBox:focus, QComboBox:on { border: 1px solid $accent; }
QLineEdit:disabled, QComboBox:disabled {
    background: $disabled_bg; color: #A3ACBB; border-color: #E7EAF0;
}
QComboBox { padding: 5px 30px 5px 10px; selection-background-color: $accent_soft; }
QComboBox::drop-down {
    subcontrol-origin: padding; subcontrol-position: top right;
    width: 28px; border: none; background: transparent;
}
QComboBox::down-arrow { image: url("$arrow"); width: 12px; height: 12px; }
QComboBox QAbstractItemView {
    background: $surface; color: $ink; border: 1px solid $input_border;
    border-radius: 8px; padding: 5px; outline: 0;
    selection-background-color: $accent_soft; selection-color: $ink;
}
QComboBox QAbstractItemView::item { min-height: 28px; padding: 3px 8px; border-radius: 6px; }
QComboBox QAbstractItemView::item:hover { background: $surface_soft; }
QComboBox QAbstractItemView::item:selected { background: $accent_soft; color: $ink; }

QCheckBox { spacing: 8px; color: #33405A; font-weight: 500; background: transparent; }
QCheckBox::indicator {
    width: 15px; height: 15px; border: 1px solid #C7D0DE;
    border-radius: 4px; background: $surface;
}
QCheckBox::indicator:hover { border-color: $accent; }
QCheckBox::indicator:checked {
    background: $accent; border-color: $accent; image: url("$check");
}
QCheckBox::indicator:disabled { background: #F1F4F8; border-color: #E4E9F0; }

QPushButton {
    background: $button_bg; border: 1px solid $button_border; border-radius: 8px;
    padding: 7px 12px; color: #2A3548; font-weight: 600; font-size: 11px;
}
QPushButton:hover { background: $button_hover_bg; border-color: $button_hover_border; }
QPushButton:pressed { background: $button_pressed_bg; }
QPushButton:disabled { background: $disabled_button_bg; border-color: #EAEEF4; color: #ADB6C5; }
QPushButton::menu-indicator {
    image: url("$arrow"); width: 12px; height: 12px;
    subcontrol-origin: padding; subcontrol-position: right center; right: 10px;
}
QPushButton#menuButton { padding-right: 30px; text-align: left; }
QPushButton#primaryButton { background: $accent; border: 1px solid $accent; color: #FFFFFF; }
QPushButton#primaryButton:hover { background: $accent_hover; border-color: $accent_hover; }
QPushButton#primaryButton:pressed { background: $accent_pressed; }
QPushButton#primaryButton:disabled { background: $accent_disabled; border-color: $accent_disabled; color: $accent_disabled_text; }
QPushButton#startButton {
    background: $accent; border: 1px solid $accent; color: #FFFFFF;
    border-radius: 8px; padding: 8px 20px; font-size: 13px; font-weight: 700;
}
QPushButton#startButton:hover { background: $accent_hover; border-color: $accent_hover; }
QPushButton#startButton:pressed { background: $accent_pressed; }
QPushButton#startButton:disabled { background: $start_disabled; border-color: $start_disabled; color: $accent_disabled_text; }
QPushButton#darkButton { background: $dark_bg; border: 1px solid $dark_bg; color: #FFFFFF; padding: 5px 8px; font-size: 11px; }
QPushButton#darkButton:hover { background: $dark_hover; border-color: $dark_hover; }
QPushButton#darkButton:pressed { background: $dark_pressed; }
QPushButton#darkButton:disabled { background: #B4BDCB; border-color: #B4BDCB; color: #F5F7FA; }
QPushButton#ghostButton { background: $surface; border: 1px solid $ghost_border; color: #4A566B; }
QPushButton#ghostButton:hover { background: $ghost_hover_bg; border-color: $ghost_hover_border; color: $ink; }
QPushButton#ghostButton:disabled { background: #F7F9FB; border-color: #EDF0F5; color: #B2BBC9; }
QPushButton#stopButton { background: $surface; border: 1px solid #F2BAC5; color: #D00026; }
QPushButton#stopButton:hover { background: #FFF3F5; border-color: #E998A8; }
QPushButton#stopButton:disabled { background: #F7F9FB; border-color: #EDF0F5; color: #B2BBC9; }
QPushButton#exportButton { background: $surface; border: 1px solid $export_border; color: $ink; font-weight: 600; }
QPushButton#exportButton:hover { background: $export_hover_bg; border-color: $accent_border; color: $accent_deep_text; }
QPushButton#exportButton:disabled { background: #F7F9FB; border-color: #EDF0F5; color: #B2BBC9; }
QPushButton#linkButton {
    background: transparent; border: none; color: $accent_text;
    padding: 2px 4px; font-weight: 600; font-size: 10px;
}
QPushButton#linkButton:hover { color: $link_hover; }
QPushButton#plotResetButton {
    background: $surface; border: 1px solid $ghost_border; color: #4A566B;
    padding: 3px 10px; font-size: 10px; font-weight: 600; border-radius: 7px;
}
QPushButton#plotResetButton:hover { background: $ghost_hover_bg; border-color: $ghost_hover_border; color: $ink; }
QPushButton#plotResetButton[manual="true"] { background: $accent_soft; border-color: $accent_border; color: $accent_deep_text; }

QTableWidget {
    background: $surface; border: none; gridline-color: transparent; outline: 0;
    color: $text; font-size: 11px;
    selection-background-color: $accent_selection; selection-color: $ink;
}
QTableWidget::item { padding: 5px 10px; border: none; border-bottom: 1px solid $table_row_border; }
QTableWidget::item:selected { background: $accent_selection; color: $ink; }
QHeaderView { background: transparent; }
QHeaderView::section {
    background: $header_bg; color: #7C879B; border: none;
    border-bottom: 1px solid $border; padding: 7px 10px;
    font-size: 10px; font-weight: 600;
}
QTableCornerButton::section { background: $header_bg; border: none; }

QPlainTextEdit#logOutput {
    background: $surface; border: 1px solid $border; border-radius: 10px;
    padding: 8px 6px 8px 10px;
    font-family: "Cascadia Mono", "Consolas", monospace; font-size: 10px;
    color: #3C4A61; selection-background-color: $accent_log_selection; selection-color: $ink;
}

QScrollBar:vertical { background: transparent; width: 8px; margin: 2px; }
QScrollBar::handle:vertical { background: #D5DCE8; border-radius: 4px; min-height: 28px; }
QScrollBar::handle:vertical:hover { background: #BFC9DA; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; background: transparent; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QScrollBar:horizontal { background: transparent; height: 8px; margin: 2px; }
QScrollBar::handle:horizontal { background: #D5DCE8; border-radius: 4px; min-width: 28px; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0px; background: transparent; }
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal { background: transparent; }

QMenu {
    background: $surface; border: 1px solid $input_border; border-radius: 10px; padding: 6px;
}
QMenu::item { padding: 8px 26px 8px 12px; border-radius: 6px; color: $text; }
QMenu::item:selected { background: $accent_soft; color: $accent_deep_text; }
QMenu::item:disabled { color: #A2ABBB; }
QMenu::separator { height: 1px; background: $border_soft; margin: 5px 8px; }
QToolTip {
    background: $dark_bg; color: #FFFFFF; border: none;
    padding: 6px 8px; border-radius: 6px; font-size: 10px;
}
QMessageBox { background: $surface; }
QMessageBox QLabel { color: $ink; font-size: 12px; background: transparent; }
QMessageBox QPushButton {
    background: $button_bg; border: 1px solid $button_border; border-radius: 7px;
    padding: 6px 18px; min-width: 64px; font-weight: 600;
}
QMessageBox QPushButton:hover { background: $button_hover_bg; }
QMessageBox QPushButton:default { background: $accent; border-color: $accent; color: #FFFFFF; }
QMessageBox QPushButton:default:hover { background: $accent_hover; }
QScrollArea#dialogScroll { background: transparent; border: none; }
QWidget#dialogScrollContent { background: transparent; }
QDialog QFrame#softCard { background: $surface_soft; }
QPushButton#windowMinButton, QPushButton#windowMaxButton, QPushButton#windowCloseButton {
    background: transparent; border: 1px solid transparent; border-radius: 8px;
    padding: 0px; margin: 0px;
}
QPushButton#windowMinButton:hover, QPushButton#windowMaxButton:hover {
    background: $window_hover_bg; border-color: $window_hover_border;
}
QPushButton#windowCloseButton:hover {
    background: #FDE8EC; border-color: #F5C2CB;
}
QLabel#headerValue[tone="green"] { color: #0E8C5E; }
QLabel#headerValue[tone="amber"] { color: #B07400; }
QLabel#headerValue[tone="muted"] { color: $header_value; }
"""
)


def app_stylesheet(theme: str | None = None) -> str:
    return _QSS.substitute(**_qss_values(theme))


def _qss_values(theme: str | None = None) -> dict[str, str]:
    """供 app_stylesheet() 使用的颜色、字体与图标绝对路径。"""
    palette = get_palette(theme)
    arrow_path = resource_path("assets", "icons", "dropdown_arrow.png").as_posix()
    check_path = resource_path("assets", "icons", "check.png").as_posix()
    values = {item.name: getattr(palette, item.name) for item in fields(ThemePalette)}
    values.update({
        "arrow": arrow_path,
        "check": check_path,
        "font": FONT_FAMILY,
        "danger": DANGER,
        "danger_text": DANGER_TEXT,
        "danger_soft": DANGER_SOFT,
        "danger_border": DANGER_BORDER,
        "green_soft": GREEN_SOFT,
        "green_border": GREEN_BORDER,
        "blue_soft": BLUE_SOFT,
        "blue_border": BLUE_BORDER,
        "amber_soft": AMBER_SOFT,
        "amber_border": AMBER_BORDER,
        "muted_text": palette.muted,
    })
    return values


def apply_application_theme(app, theme: str | None = None) -> str:
    """在 QApplication 上应用指定全局主题并通知所有已打开窗口，返回规范主题名。"""
    global _ACTIVE_THEME
    target = current_theme() if theme is None else normalize_theme(theme)
    palette = get_palette(target)
    _ACTIVE_THEME = target
    if app is not None:
        if not getattr(app, "_battery_logger_fusion_ready", False):
            app.setStyle("Fusion")
            app.setFont(QFont("Microsoft YaHei UI", 9))
            setattr(app, "_battery_logger_fusion_ready", True)
        if getattr(app, "_battery_logger_palette_name", None) != target:
            app.setPalette(_application_palette(palette))
            setattr(app, "_battery_logger_palette_name", target)
        desired_qss = app_stylesheet(target)
        if app.styleSheet() != desired_qss:
            app.setStyleSheet(desired_qss)
    theme_signals().themeChanged.emit(target)
    refresh_theme_widgets(app)
    return target
