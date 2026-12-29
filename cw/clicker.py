"""کلیک چپ ویندوز روی نقطهٔ شرط، با برگرداندن مکان‌نمای قبلی."""
from __future__ import annotations

import ctypes
import time
from decimal import Decimal

user32 = ctypes.WinDLL("user32", use_last_error=True)
WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
LEFT_DOWN = 0x0002
LEFT_UP = 0x0004
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_VIRTUALDESK = 0x4000
SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79
SW_RESTORE = 9

user32.EnumWindows.argtypes = [WNDENUMPROC, ctypes.c_void_p]
user32.EnumWindows.restype = ctypes.c_bool
user32.IsWindowVisible.argtypes = [ctypes.c_void_p]
user32.IsWindowVisible.restype = ctypes.c_bool
user32.GetWindowTextLengthW.argtypes = [ctypes.c_void_p]
user32.GetWindowTextLengthW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int
user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
user32.ShowWindow.restype = ctypes.c_bool
user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
user32.SetForegroundWindow.restype = ctypes.c_bool
user32.GetForegroundWindow.restype = ctypes.c_void_p


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class _KeyboardInput(ctypes.Structure):
    _fields_ = [("vk", ctypes.c_ushort), ("scan", ctypes.c_ushort),
                ("flags", ctypes.c_ulong), ("time", ctypes.c_ulong),
                ("extra", ctypes.c_size_t)]


class _InputData(ctypes.Union):
    # INPUT also holds MOUSEINPUT, the largest member of the Win32 union.
    _fields_ = [("key", _KeyboardInput),
                ("mouse", ctypes.c_byte * (32 if ctypes.sizeof(ctypes.c_void_p) == 8 else 24))]


class _Input(ctypes.Structure):
    _fields_ = [("kind", ctypes.c_ulong), ("data", _InputData)]


def _send_number(text: str) -> None:
    """Send literal ASCII digits and point together, independent of keyboard layout."""
    events = (_Input * (2 * len(text)))()
    for i, char in enumerate(text):
        for up in (0, 1):
            event = events[2 * i + up]
            event.kind = 1  # INPUT_KEYBOARD
            event.data.key = _KeyboardInput(0, ord(char), 0x04 | (up * 0x02), 0, 0)
    if user32.SendInput(len(events), events, ctypes.sizeof(_Input)) != len(events):
        raise OSError("ارسال کامل عدد به فیلد انجام نشد")


def focus_game_window() -> bool:
    """Bring the visible Nanogames Edge window forward before screen reads."""
    target = None

    def visit(hwnd, _):
        nonlocal target
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        title = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, title, len(title))
        if "nanogames" in title.value.lower():
            target = hwnd
            return False
        return True

    user32.EnumWindows(WNDENUMPROC(visit), 0)
    if not target:
        return False
    user32.ShowWindow(target, SW_RESTORE)
    user32.SetForegroundWindow(target)
    time.sleep(.12)
    foreground = user32.GetForegroundWindow()
    if foreground == target:
        return True
    title = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(foreground, title, len(title))
    return "nanogames" in title.value.lower()


def click_point(x: int, y: int, restore: bool = True, gap: float = 0.03) -> None:
    old = POINT()
    ctypes.set_last_error(0)
    if restore and not user32.GetCursorPos(ctypes.byref(old)):
        raise ctypes.WinError(ctypes.get_last_error())
    ctypes.set_last_error(0)
    if not user32.SetCursorPos(int(x), int(y)):
        raise ctypes.WinError(ctypes.get_last_error())
    time.sleep(gap)
    user32.mouse_event(LEFT_DOWN, 0, 0, 0, 0)
    time.sleep(gap)
    user32.mouse_event(LEFT_UP, 0, 0, 0, 0)
    if restore:
        time.sleep(gap)
        user32.SetCursorPos(old.x, old.y)


def scroll_up(x: int, y: int) -> None:
    old = POINT()
    if not user32.GetCursorPos(ctypes.byref(old)) or not user32.SetCursorPos(x, y):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        user32.mouse_event(0x0800, 0, 0, 120 * 18, 0)
        time.sleep(.05)
    finally:
        user32.SetCursorPos(old.x, old.y)


def _tap(vk: int, gap: float = .03) -> None:
    user32.keybd_event(vk, 0, 0, 0)
    time.sleep(gap)
    user32.keybd_event(vk, 0, 0x0002, 0)
    time.sleep(gap)


def amount_text(value) -> str:
    """The stake exactly as it will be read back: 0.400000000 -> '0.4'.

    Trailing zeros must go (the site limits the decimals it shows) but the
    point stays: typing digits only turned a 0.4 stake into 0.
    """
    if isinstance(value, int):
        return str(value)
    if not isinstance(value, Decimal):
        value = Decimal(str(value))
    return format(value.normalize(), 'f')


def set_numeric_value(x: int, y: int, value) -> None:
    """Focus a numeric input and replace its contents (user-started runtime).

    The field is given time to register Ctrl+A before the first digit, or the
    typed value is appended to the old one instead of replacing it.
    """
    click_point(x, y)
    time.sleep(.2)
    # Without a short pause the selection is ignored and typing appends to the
    # old value instead of replacing it.
    user32.keybd_event(0x11, 0, 0, 0)
    user32.keybd_event(0x41, 0, 0, 0)
    time.sleep(.05)
    user32.keybd_event(0x41, 0, 0x0002, 0)
    user32.keybd_event(0x11, 0, 0x0002, 0)
    time.sleep(.15)
    _send_number(amount_text(value))
    time.sleep(.1)
    _tap(0x09)
