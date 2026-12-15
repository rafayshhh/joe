"""Window-perching helper: finds the top-right ledge of the active desktop window."""

from __future__ import annotations

import ctypes
import os
from ctypes import wintypes


def _setup_user32():
    user32 = ctypes.windll.user32
    user32.GetForegroundWindow.argtypes = []
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.GetClassNameW.argtypes = [wintypes.HWND, ctypes.c_wchar_p, ctypes.c_int]
    user32.GetClassNameW.restype = ctypes.c_int
    user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    user32.MonitorFromWindow.restype = wintypes.HMONITOR
    return user32


def find_active_window_perch(
    sprite_size: int,
    exclude_hwnd: int = 0,
    dpr: float = 1.0,
) -> tuple[int, int] | None:
    """Return logical (x, y) to perch Joe on the top-right edge of the foreground window, or None."""
    if os.name != "nt":
        return None
    try:
        user32 = _setup_user32()
        hwnd = int(user32.GetForegroundWindow() or 0)
        if not hwnd or hwnd == exclude_hwnd:
            return None
        if user32.IsIconic(hwnd):
            return None
        rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return None
        scale = max(0.5, float(dpr or 1.0))
        left = int(rect.left / scale)
        top = int(rect.top / scale)
        right = int(rect.right / scale)
        bottom = int(rect.bottom / scale)
        width = right - left
        height = bottom - top
        if width < sprite_size + 80 or height < 120:
            return None
        x = right - sprite_size - 16
        y = top - int(sprite_size * 0.72)
        return x, y
    except Exception:
        return None


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_ulong),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", ctypes.c_ulong),
    ]


def is_fullscreen_app_active(exclude_hwnd: int = 0) -> bool:
    """Return True if a non-shell foreground window covers its entire monitor."""
    if os.name != "nt":
        return False
    try:
        user32 = _setup_user32()
        user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(_MONITORINFO)]
        user32.GetMonitorInfoW.restype = wintypes.BOOL
        hwnd = int(user32.GetForegroundWindow() or 0)
        if not hwnd or hwnd == exclude_hwnd or user32.IsIconic(hwnd):
            return False
        cls_buf = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(hwnd, cls_buf, 64)
        if cls_buf.value in {"Progman", "WorkerW", "Shell_TrayWnd"}:
            return False
        wrect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(wrect)):
            return False
        monitor = user32.MonitorFromWindow(hwnd, 2)
        if not monitor:
            return False
        mi = _MONITORINFO()
        mi.cbSize = ctypes.sizeof(_MONITORINFO)
        if not user32.GetMonitorInfoW(monitor, ctypes.byref(mi)):
            return False
        m = mi.rcMonitor
        return (
            wrect.left <= m.left + 2
            and wrect.top <= m.top + 2
            and wrect.right >= m.right - 2
            and wrect.bottom >= m.bottom - 2
        )
    except Exception:
        return False
