"""Unicode input for foreground Windows editors without touching the clipboard."""

import ctypes
import os
import sys
from ctypes import wintypes


class Keyboard(ctypes.Structure):
    _fields_ = [
        ("vk", wintypes.WORD),
        ("scan", wintypes.WORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("extra", ctypes.c_size_t),
    ]


class Payload(ctypes.Union):
    _fields_ = [
        ("key", Keyboard),
        (
            "mouse_size",
            ctypes.c_byte * (32 if ctypes.sizeof(ctypes.c_void_p) == 8 else 24),
        ),
    ]


class Input(ctypes.Structure):
    _fields_ = [("kind", wintypes.DWORD), ("payload", Payload)]


class Focus(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("windows", wintypes.HWND * 6),
        ("caret", wintypes.RECT),
    ]


def foreground():
    if sys.platform != "win32":
        return None
    info = Focus()
    info.size = ctypes.sizeof(info)
    user = ctypes.windll.user32
    if not user.GetGUIThreadInfo(0, ctypes.byref(info)):
        return None
    active, focus = info.windows[:2]
    if not active or not focus:
        return None
    pid = wintypes.DWORD()
    if (
        not user.GetWindowThreadProcessId(wintypes.HWND(focus), ctypes.byref(pid))
        or pid.value == os.getpid()
    ):
        return None
    return active, focus, pid.value


def enter(text, target):
    if not target or not text or len(text) > 8192:
        return False
    # No Enter or Tab key events. Dictation must never submit a form.
    encoded = text.encode("utf-16-le")
    events = (Input * len(encoded))()
    for i in range(0, len(encoded), 2):
        code = int.from_bytes(encoded[i : i + 2], "little")
        for j, flags in enumerate((4, 6)):
            events[i + j].kind = 1
            events[i + j].payload.key = Keyboard(0, code, flags, 0, 0)
    if foreground() != target:
        return False
    sent = ctypes.windll.user32.SendInput(len(events), events, ctypes.sizeof(Input))
    return sent == len(events)
