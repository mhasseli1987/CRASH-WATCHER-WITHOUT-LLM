"""کلیک چپ ویندوز روی نقطهٔ شرط، با برگرداندن مکان‌نمای قبلی."""
from __future__ import annotations

import ctypes
import time
from decimal import Decimal

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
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
CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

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
user32.OpenClipboard.argtypes = [ctypes.c_void_p]
user32.OpenClipboard.restype = ctypes.c_bool
user32.CloseClipboard.restype = ctypes.c_bool
user32.EmptyClipboard.restype = ctypes.c_bool
user32.GetClipboardData.argtypes = [ctypes.c_uint]
user32.GetClipboardData.restype = ctypes.c_void_p
user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
user32.SetClipboardData.restype = ctypes.c_void_p
kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = ctypes.c_void_p
kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
kernel32.GlobalUnlock.restype = ctypes.c_bool
kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
kernel32.GlobalFree.restype = ctypes.c_void_p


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


def _open_clipboard():
    for _ in range(8):
        if user32.OpenClipboard(None):
            return True
        time.sleep(.03)
    return False


def get_clipboard_text():
    """Clipboard text, or None when the clipboard is busy/non-text/empty."""
    if not _open_clipboard():
        return None
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return None
        pointer = kernel32.GlobalLock(handle)
        if not pointer:
            return None
        try:
            return ctypes.wstring_at(pointer)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def set_clipboard_text(text: str) -> bool:
    """Replace the clipboard with text; used to put the user's clipboard back."""
    data = (text + '\0').encode('utf-16-le')
    if not _open_clipboard():
        return False
    try:
        user32.EmptyClipboard()
        handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not handle:
            return False
        pointer = kernel32.GlobalLock(handle)
        if not pointer:
            kernel32.GlobalFree(handle)
            return False
        try:
            ctypes.memmove(pointer, data, len(data))
        finally:
            kernel32.GlobalUnlock(handle)
        if not user32.SetClipboardData(CF_UNICODETEXT, handle):
            kernel32.GlobalFree(handle)
            return False
        return True
    finally:
        user32.CloseClipboard()


def _select_all_and_copy() -> None:
    """Ctrl+A then Ctrl+C without releasing Ctrl between the two keys."""
    user32.keybd_event(0x11, 0, 0, 0)
    time.sleep(.03)
    user32.keybd_event(0x41, 0, 0, 0)
    time.sleep(.06)
    user32.keybd_event(0x41, 0, 0x0002, 0)
    time.sleep(.02)
    user32.keybd_event(0x43, 0, 0, 0)
    time.sleep(.06)
    user32.keybd_event(0x43, 0, 0x0002, 0)
    time.sleep(.02)
    user32.keybd_event(0x11, 0, 0x0002, 0)
    time.sleep(.12)


def copy_field_text(x: int, y: int):
    """Copy the numeric field at x,y and return its exact text.

    OCR can merge tightly rendered digits (1.71 reads as 1.7), while the
    browser's own copy contains the exact input value. The previous text
    clipboard is restored so verification does not clobber the user's text.
    """
    previous = get_clipboard_text()
    # Put a marker on the clipboard first: a read that equals the marker means
    # the copy shortcut failed, and the user's old text must not be mistaken
    # for the field value.
    marker = f'__crash_watcher_clipboard_{time.monotonic_ns()}__'
    marked = bool(set_clipboard_text(marker))
    click_point(x, y)
    time.sleep(.2)
    _select_all_and_copy()
    copied = None
    for _ in range(4):
        text = get_clipboard_text()
        if text is not None and text != (marker if marked else previous):
            copied = text
            break
        time.sleep(.08)
    if previous is not None:
        set_clipboard_text(previous)
    return copied
