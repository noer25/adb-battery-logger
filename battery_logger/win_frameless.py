"""Windows 无边框窗口支持：DWM 外观与最大化工作区限制，拖动/缩放由 Qt 系统移动接口驱动。"""

import ctypes
from ctypes import wintypes

from PySide6.QtCore import Qt

WM_GETMINMAXINFO = 0x0024

GWL_STYLE = -16
WS_SYSMENU = 0x00080000
WS_MINIMIZEBOX = 0x00020000
WS_MAXIMIZEBOX = 0x00010000
WS_THICKFRAME = 0x00040000

DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWCP_ROUND = 2
MONITOR_DEFAULTTONEAREST = 2
BORDER_HIT_PX = 7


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


def handle_native_message(window, message) -> tuple[bool, int] | None:
    msg = wintypes.MSG.from_address(int(message))
    if msg.message == WM_GETMINMAXINFO:
        apply_minmax_info(window, int(msg.lParam))
        return (True, 0)
    return None


def resize_edges_at(window, local_x: float, local_y: float, border_px: int = BORDER_HIT_PX):
    """返回窗口边缘命中位（Qt.Edge 组合）；最大化时返回空边集合。"""
    empty = Qt.Edge(0)
    if window.isMaximized():
        return empty
    edges = empty
    w = window.width()
    h = window.height()
    if local_x < border_px:
        edges = edges | Qt.Edge.LeftEdge
    elif local_x >= w - border_px:
        edges = edges | Qt.Edge.RightEdge
    if local_y < border_px:
        edges = edges | Qt.Edge.TopEdge
    elif local_y >= h - border_px:
        edges = edges | Qt.Edge.BottomEdge
    return edges


def cursor_shape_for_edges(edges) -> Qt.CursorShape | None:
    left = bool(edges & Qt.Edge.LeftEdge)
    right = bool(edges & Qt.Edge.RightEdge)
    top = bool(edges & Qt.Edge.TopEdge)
    bottom = bool(edges & Qt.Edge.BottomEdge)
    if (top and left) or (bottom and right):
        return Qt.CursorShape.SizeFDiagCursor
    if (top and right) or (bottom and left):
        return Qt.CursorShape.SizeBDiagCursor
    if left or right:
        return Qt.CursorShape.SizeHorCursor
    if top or bottom:
        return Qt.CursorShape.SizeVerCursor
    return None
