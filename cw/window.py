"""نگه‌داشتن پنجرهٔ Edge در جای کالیبره‌شده: ضبط مختصات و بازگردانی آن.

کالیبراسیون به مختصات مطلق صفحه بسته است؛ اگر پنجرهٔ Edge جابه‌جا شود همهٔ
نواحی خوانده‌شده غلط می‌شوند. این ماژول جای پنجرهٔ Nanogames را ذخیره می‌کند
و در شروع هر اجرا همان‌جا برمی‌گرداند تا کالیبره دوباره لازم نشود.
"""
from __future__ import annotations

import ctypes
import time

user32 = ctypes.WinDLL("user32", use_last_error=True)
WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)

SW_RESTORE = 9
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
TITLE_HINT = "nanogames"
# یک پنجرهٔ هم‌جا دوباره جابه‌جا نمی‌شود؛ چند پیکسل خطای ویندوز مهم نیست.
TOLERANCE = 2


class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


user32.EnumWindows.argtypes = [WNDENUMPROC, ctypes.c_void_p]
user32.EnumWindows.restype = ctypes.c_bool
user32.IsWindowVisible.argtypes = [ctypes.c_void_p]
user32.IsWindowVisible.restype = ctypes.c_bool
user32.IsWindow.argtypes = [ctypes.c_void_p]
user32.IsWindow.restype = ctypes.c_bool
user32.GetWindowTextLengthW.argtypes = [ctypes.c_void_p]
user32.GetWindowTextLengthW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int
user32.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(RECT)]
user32.GetWindowRect.restype = ctypes.c_bool
user32.IsZoomed.argtypes = [ctypes.c_void_p]
user32.IsZoomed.restype = ctypes.c_bool
user32.IsIconic.argtypes = [ctypes.c_void_p]
user32.IsIconic.restype = ctypes.c_bool
user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
user32.ShowWindow.restype = ctypes.c_bool
user32.SetWindowPos.argtypes = [
    ctypes.c_void_p, ctypes.c_void_p,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint,
]
user32.SetWindowPos.restype = ctypes.c_bool


def find_game_window():
    """پنجرهٔ قابل‌دیدن Nanogames در Edge؛ None اگر باز نباشد."""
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
        if TITLE_HINT in title.value.lower():
            target = hwnd
            return False
        return True

    user32.EnumWindows(WNDENUMPROC(visit), 0)
    return target


def window_box(hwnd):
    """مستطیل بیرونی پنجره به مختصات مطلق دسکتاپ."""
    if not hwnd:
        return None
    rect = RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return None
    return {
        "x": int(rect.left),
        "y": int(rect.top),
        "width": max(1, int(rect.right - rect.left)),
        "height": max(1, int(rect.bottom - rect.top)),
    }


def capture_game_window():
    """وضعیت فعلی پنجره را برای ذخیره برمی‌گرداند."""
    hwnd = find_game_window()
    box = window_box(hwnd)
    if box is None:
        return None
    box["maximized"] = bool(user32.IsZoomed(hwnd))
    return box


def _matches(now, wanted) -> bool:
    try:
        return all(
            abs(int(now[key]) - int(wanted[key])) <= TOLERANCE
            for key in ("x", "y", "width", "height")
        )
    except (KeyError, TypeError, ValueError):
        return False


def place_game_window(saved) -> bool:
    """پنجره را دقیقاً به مختصات ذخیره‌شده می‌برد؛ True یعنی همان‌جا ایستاد."""
    if not isinstance(saved, dict) or int(saved.get("width") or 0) <= 0:
        return False
    hwnd = find_game_window()
    if not hwnd:
        return False
    wanted = {
        "x": int(saved.get("x", 0)),
        "y": int(saved.get("y", 0)),
        "width": int(saved["width"]),
        "height": max(1, int(saved.get("height") or 0)),
    }
    if user32.IsIconic(hwnd) or user32.IsZoomed(hwnd):
        # پنجرهٔ مینیمایز یا ماکسیمایز SetWindowPos را نادیده می‌گیرد.
        user32.ShowWindow(hwnd, SW_RESTORE)
        time.sleep(.25)
    now = window_box(hwnd)
    if now and _matches(now, wanted):
        return True
    user32.SetWindowPos(
        hwnd, 0,
        wanted["x"], wanted["y"], wanted["width"], wanted["height"],
        SWP_NOZORDER | SWP_NOACTIVATE,
    )
    time.sleep(.3)
    now = window_box(hwnd)
    return bool(now and _matches(now, wanted))
