"""Windows 无边框窗口的原生支持：拖动标题栏、原生缩放、最大化不遮任务栏、阴影与圆角。"""

import ctypes
from ctypes import wintypes

from PySide6.QtWidgets import QComboBox, QLineEdit, QPushButton, QTabBar

WM_NCHITTEST = 0x0084
WM_GETMINMAXINFO = 0x0024

HTCLIENT = 1
HTCAPTION = 2
HTLEFT = 10
HTRIGHT = 11
HTTOP = 12
HTTOPLEFT = 13
HTTOPRIGHT = 14
HTBOTTOM = 15
HTBOTTOMLEFT = 16
HTBOTTOMRIGHT = 17

GWL_STYLE = -16
WS_SYSMENU = 0x00080000
WS_MINIMIZEBOX = 0x00020000
WS_MAXIMIZEBOX = 0x00010000
WS_THICKFRAME = 0x00040000

DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWCP_ROUND = 2
MONITOR_DEFAULTTONEAREST = 2


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class _RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class _MINMAXINFO(ctypes.Structure):
    _fields_ = [
        ("ptReserved", _POINT),
        ("ptMaxSize", _POINT),
        ("ptMaxPosition", _POINT),
        ("ptMinTrackSize", _POINT),
        ("ptMaxTrackSize", _POINT),
    ]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", _RECT),
        ("rcWork", _RECT),
        ("dwFlags", wintypes.DWORD),
    ]


class _MARGINS(ctypes.Structure):
    _fields_ = [("cxLeftWidth", ctypes.c_int), ("cxRightWidth", ctypes.c_int), ("cyTopHeight", ctypes.c_int), ("cyBottomHeight", ctypes.c_int)]


def apply_frameless_attributes(hwnd: int) -> None:
    if not hwnd:
        return
    user32 = ctypes.windll.user32
    get_long = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
    set_long = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
    get_long.argtypes = [wintypes.HWND, ctypes.c_int]
    get_long.restype = ctypes.c_ssize_t
    set_long.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    set_long.restype = ctypes.c_ssize_t

    handle = wintypes.HWND(int(hwnd))
    style = int(get_long(handle, GWL_STYLE))
    new_style = style | WS_SYSMENU | WS_MINIMIZEBOX | WS_MAXIMIZEBOX | WS_THICKFRAME
    if new_style != style:
        set_long(handle, GWL_STYLE, new_style)
        user32.SetWindowPos.argtypes = [
            wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT,
        ]
        user32.SetWindowPos(handle, None, 0, 0, 0, 0, 0x0020 | 0x0001 | 0x0002 | 0x0004)

    try:
        dwmapi = ctypes.windll.dwmapi
        preference = ctypes.c_int(DWMWCP_ROUND)
        dwmapi.DwmSetWindowAttribute(handle, DWMWA_WINDOW_CORNER_PREFERENCE, ctypes.byref(preference), ctypes.sizeof(preference))
        margins = _MARGINS(1, 1, 1, 1)
        dwmapi.DwmExtendFrameIntoClientArea(handle, ctypes.byref(margins))
    except Exception:
        pass


def hit_test_local(window, top_bar_widget, local_x: float, local_y: float, border_px: int = 6) -> int | None:
    if not window.isMaximized():
        left = local_x < border_px
        right = local_x >= window.width() - border_px
        top = local_y < border_px
        bottom = local_y >= window.height() - border_px
        if top and left:
            return HTTOPLEFT
        if top and right:
            return HTTOPRIGHT
        if bottom and left:
            return HTBOTTOMLEFT
        if bottom and right:
            return HTBOTTOMRIGHT
        if left:
            return HTLEFT
        if right:
            return HTRIGHT
        if top:
            return HTTOP
        if bottom:
            return HTBOTTOM

    if top_bar_widget is not None and top_bar_widget.geometry().contains(int(round(local_x)), int(round(local_y))):
        widget = window.childAt(int(round(local_x)), int(round(local_y)))
        while widget is not None:
            if isinstance(widget, (QPushButton, QTabBar, QLineEdit, QComboBox)):
                return HTCLIENT
            if widget is top_bar_widget:
                break
            widget = widget.parentWidget()
        return HTCAPTION
    return None


def hit_test(window, top_bar_widget, lparam: int, border_px: int = 6) -> int | None:
    """WM_NCHITTEST 的屏幕坐标是物理像素；用 ScreenToClient 后除以 DPR 转成 Qt 窗口内逻辑坐标。"""
    if not window.winId():
        return None
    sx = ctypes.c_short(lparam & 0xFFFF).value
    sy = ctypes.c_short((lparam >> 16) & 0xFFFF).value
    pt = wintypes.POINT(sx, sy)
    ctypes.windll.user32.ScreenToClient(wintypes.HWND(int(window.winId())), ctypes.byref(pt))
    dpr = float(window.devicePixelRatioF() or 1.0)
    return hit_test_local(window, top_bar_widget, pt.x / dpr, pt.y / dpr, border_px)


def apply_minmax_info(window, lparam: int) -> None:
    info = _MINMAXINFO.from_address(int(lparam))
    user32 = ctypes.windll.user32
    user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    user32.MonitorFromWindow.restype = wintypes.HMONITOR
    user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(_MONITORINFO)]
    user32.GetMonitorInfoW.restype = wintypes.BOOL

    monitor = _MONITORINFO()
    monitor.cbSize = ctypes.sizeof(_MONITORINFO)
    handle = wintypes.HWND(int(window.winId()))
    hmon = user32.MonitorFromWindow(handle, MONITOR_DEFAULTTONEAREST)
    if not hmon or not user32.GetMonitorInfoW(hmon, ctypes.byref(monitor)):
        work = _RECT()
        if not user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(work), 0):
            return
        monitor.rcMonitor = work
        monitor.rcWork = work

    work = monitor.rcWork
    mon_rect = monitor.rcMonitor
    info.ptMaxPosition.x = work.left - mon_rect.left
    info.ptMaxPosition.y = work.top - mon_rect.top
    info.ptMaxSize.x = work.right - work.left
    info.ptMaxSize.y = work.bottom - work.top

    dpr = float(window.devicePixelRatioF() or 1.0)
    info.ptMinTrackSize.x = max(1, int(round(window.minimumWidth() * dpr)))
    info.ptMinTrackSize.y = max(1, int(round(window.minimumHeight() * dpr)))


def handle_native_message(window, top_bar_widget, message) -> tuple[bool, int] | None:
    msg = wintypes.MSG.from_address(int(message))
    if msg.message == WM_NCHITTEST:
        ht = hit_test(window, top_bar_widget, int(msg.lParam))
        if ht is not None:
            return (True, ht)
    elif msg.message == WM_GETMINMAXINFO:
        apply_minmax_info(window, int(msg.lParam))
        return (True, 0)
    return None
