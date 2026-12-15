"""Native behaviour for the frameless window on Windows.

pywebview's frameless mode removes the whole frame, which also removes Aero Snap, Win+Arrow,
resizing and a maximize that respects the taskbar. Here the window keeps the frame *styles*
(caption, thick frame, min/max boxes) so the system treats it as a normal window, while
``WM_NCCALCSIZE`` gives the entire window to the web page, which paints its own 36px title bar.

Moving and resizing are started from the page (mouse down on the title bar or an edge) and
handed to the system's own move/size loop, so snapping, drag-to-restore and the snap layouts
keyboard shortcuts behave exactly as for any native window.

Everything here must run on the window's UI thread.
"""
from __future__ import annotations

import ctypes
import logging
import sys
from ctypes import wintypes

log = logging.getLogger(__name__)

GWL_STYLE = -16
WS_CAPTION = 0x00C00000
WS_THICKFRAME = 0x00040000
WS_SYSMENU = 0x00080000
WS_MINIMIZEBOX = 0x00020000
WS_MAXIMIZEBOX = 0x00010000
FRAME_STYLES = WS_CAPTION | WS_THICKFRAME | WS_SYSMENU | WS_MINIMIZEBOX | WS_MAXIMIZEBOX

WM_GETMINMAXINFO = 0x0024
WM_NCDESTROY = 0x0082
WM_NCCALCSIZE = 0x0083
WM_NCACTIVATE = 0x0086
WM_NCLBUTTONDOWN = 0x00A1

HTCAPTION = 2
RESIZE_EDGES = {"left": 10, "right": 11, "top": 12, "topleft": 13, "topright": 14,
                "bottom": 15, "bottomleft": 16, "bottomright": 17}

SWP_NOSIZE, SWP_NOMOVE, SWP_NOZORDER, SWP_NOACTIVATE, SWP_FRAMECHANGED = 0x1, 0x2, 0x4, 0x10, 0x20
MONITOR_DEFAULTTONEAREST = 2
SM_SWAPBUTTON = 23
VK_LBUTTON, VK_RBUTTON = 0x01, 0x02

DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWCP_ROUNDSMALL = 3          # Windows 11's small (≈4px) corners, inside the 0–4px rule
DWMWA_BORDER_COLOR = 34

SUBCLASS_ID = 0xC0_31C5


def hex_to_colorref(value: str) -> int:
    value = value.lstrip("#")
    r, g, b = int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)
    return r | (g << 8) | (b << 16)


def edge_code(edge: str) -> int:
    try:
        return RESIZE_EDGES[edge]
    except KeyError:
        raise ValueError(f"未知窗口边缘：{edge}") from None


if sys.platform == "win32":
    LRESULT = ctypes.c_ssize_t
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    comctl32 = ctypes.WinDLL("comctl32")
    dwmapi = ctypes.WinDLL("dwmapi")

    class NCCALCSIZE_PARAMS(ctypes.Structure):
        _fields_ = [("rgrc", wintypes.RECT * 3), ("lppos", ctypes.c_void_p)]

    class MINMAXINFO(ctypes.Structure):
        _fields_ = [("ptReserved", wintypes.POINT), ("ptMaxSize", wintypes.POINT),
                    ("ptMaxPosition", wintypes.POINT), ("ptMinTrackSize", wintypes.POINT),
                    ("ptMaxTrackSize", wintypes.POINT)]

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                    ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

    SUBCLASSPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM,
                                      wintypes.LPARAM, ctypes.c_size_t, ctypes.c_size_t)

    user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_int, wintypes.UINT]
    user32.IsZoomed.argtypes = [wintypes.HWND]
    user32.MonitorFromWindow.restype = wintypes.HMONITOR
    user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)]
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    user32.GetAsyncKeyState.restype = ctypes.c_short
    comctl32.SetWindowSubclass.argtypes = [wintypes.HWND, SUBCLASSPROC, ctypes.c_size_t, ctypes.c_size_t]
    comctl32.RemoveWindowSubclass.argtypes = [wintypes.HWND, SUBCLASSPROC, ctypes.c_size_t]
    comctl32.DefSubclassProc.restype = LRESULT
    comctl32.DefSubclassProc.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    dwmapi.DwmSetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]

    def _monitor(hwnd):
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        monitor = user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
        if not monitor or not user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            return None
        work = info.rcWork
        mon = info.rcMonitor
        if (work.left, work.top, work.right, work.bottom) == (mon.left, mon.top, mon.right, mon.bottom):
            # An auto-hidden taskbar only reappears if one pixel of screen stays uncovered.
            work = wintypes.RECT(work.left, work.top, work.right, work.bottom - 1)
        return mon, work

    def _primary_button_down() -> bool:
        vk = VK_RBUTTON if user32.GetSystemMetrics(SM_SWAPBUTTON) else VK_LBUTTON
        return bool(user32.GetAsyncKeyState(vk) & 0x8000)

    class NativeFrame:
        def __init__(self, hwnd: int):
            self.hwnd = wintypes.HWND(hwnd)
            self._proc = SUBCLASSPROC(self._window_proc)  # kept alive for the window's lifetime
            self.installed = False

        def install(self):
            style = user32.GetWindowLongPtrW(self.hwnd, GWL_STYLE)
            user32.SetWindowLongPtrW(self.hwnd, GWL_STYLE, style | FRAME_STYLES)
            if not comctl32.SetWindowSubclass(self.hwnd, self._proc, SUBCLASS_ID, 0):
                raise OSError("SetWindowSubclass failed")
            self.installed = True
            user32.SetWindowPos(self.hwnd, None, 0, 0, 0, 0,
                                SWP_FRAMECHANGED | SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE)
            self._dwm_int(DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_ROUNDSMALL)

        def set_border_color(self, hex_color: str):
            self._dwm_int(DWMWA_BORDER_COLOR, hex_to_colorref(hex_color))

        def _dwm_int(self, attribute: int, value: int):
            data = ctypes.c_int(value)
            # Older Windows versions reject attributes they do not know; nothing to do then.
            dwmapi.DwmSetWindowAttribute(self.hwnd, attribute, ctypes.byref(data), ctypes.sizeof(data))

        def begin_move(self) -> bool:
            return self._system_loop(HTCAPTION)

        def begin_resize(self, edge: str) -> bool:
            if user32.IsZoomed(self.hwnd):
                return False
            return self._system_loop(edge_code(edge))

        def _system_loop(self, hit: int) -> bool:
            # A quick click may already be over: starting the loop then would glue the window
            # to the pointer until the next click.
            if not _primary_button_down():
                return False
            point = wintypes.POINT()
            user32.GetCursorPos(ctypes.byref(point))
            user32.ReleaseCapture()
            lparam = ((point.y & 0xFFFF) << 16) | (point.x & 0xFFFF)
            user32.PostMessageW(self.hwnd, WM_NCLBUTTONDOWN, hit, lparam)
            return True

        def _window_proc(self, hwnd, msg, wparam, lparam, _id, _data):
            try:
                if msg == WM_NCCALCSIZE and wparam:
                    if user32.IsZoomed(hwnd):
                        found = _monitor(hwnd)
                        if found:
                            params = NCCALCSIZE_PARAMS.from_address(lparam)
                            rect, work = params.rgrc[0], found[1]
                            rect.left, rect.top = max(rect.left, work.left), max(rect.top, work.top)
                            rect.right, rect.bottom = min(rect.right, work.right), min(rect.bottom, work.bottom)
                    return 0  # the whole window is client area: no system-drawn frame
                if msg == WM_NCACTIVATE:
                    # -1 stops the system repainting a frame we do not have on focus changes.
                    return comctl32.DefSubclassProc(hwnd, msg, wparam, -1)
                if msg == WM_GETMINMAXINFO:
                    result = comctl32.DefSubclassProc(hwnd, msg, wparam, lparam)  # keeps MinimumSize
                    found = _monitor(hwnd)
                    if found:
                        mon, work = found
                        info = MINMAXINFO.from_address(lparam)
                        info.ptMaxPosition.x, info.ptMaxPosition.y = work.left - mon.left, work.top - mon.top
                        info.ptMaxSize.x, info.ptMaxSize.y = work.right - work.left, work.bottom - work.top
                    return result
                if msg == WM_NCDESTROY:
                    comctl32.RemoveWindowSubclass(hwnd, self._proc, SUBCLASS_ID)
                    self.installed = False
            except Exception:  # never let an exception unwind through the window procedure
                log.exception("frame window procedure failed")
            return comctl32.DefSubclassProc(hwnd, msg, wparam, lparam)
else:  # pragma: no cover - the desktop shell targets Windows
    class NativeFrame:
        def __init__(self, hwnd: int):
            self.installed = False

        def install(self):
            raise OSError("Native frame is only available on Windows")

        def set_border_color(self, hex_color: str):
            pass

        def begin_move(self) -> bool:
            return False

        def begin_resize(self, edge: str) -> bool:
            return False
