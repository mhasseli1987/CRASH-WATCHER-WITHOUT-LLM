"""کلیک چپ ویندوز روی نقطهٔ شرط، با برگرداندن مکان‌نمای قبلی."""
from __future__ import annotations

import ctypes
import time

user32 = ctypes.windll.user32
LEFT_DOWN = 0x0002
LEFT_UP = 0x0004
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_VIRTUALDESK = 0x4000
SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


def click_point(x: int, y: int, restore: bool = True, gap: float = 0.03) -> None:
    old = POINT()
    user32.GetCursorPos(ctypes.byref(old))
    user32.SetLastError(0)
    if not user32.SetCursorPos(int(x), int(y)):
        raise ctypes.WinError(ctypes.get_last_error())
    time.sleep(gap)
    user32.mouse_event(LEFT_DOWN, 0, 0, 0, 0)
    time.sleep(gap)
    user32.mouse_event(LEFT_UP, 0, 0, 0, 0)
    if restore:
        time.sleep(gap)
        user32.SetCursorPos(old.x, old.y)


def set_numeric_value(x: int, y: int, value) -> None:
    """Focus a numeric input and replace its contents (user-started runtime)."""
    click_point(x, y)
    def key(vk, up=False):
        user32.keybd_event(vk, 0, 0x0002 if up else 0, 0)
    key(0x11)
    key(0x41)
    key(0x41, True)
    key(0x11, True)
    for char in format(value, 'f'):
        vk = 0xBE if char == '.' else ord(char)
        key(vk)
        key(vk, True)
    key(0x09)
    key(0x09, True)
