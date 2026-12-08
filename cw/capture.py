"""گرفتن ناحیهٔ صفحه با mss (BGR)."""
from __future__ import annotations

import numpy as np
import time

try:
    import mss
except Exception:  # pragma: no cover
    mss = None


def to_box(region: dict, monitors=None) -> dict:
    box = {
        "left": int(region.get("x", 0)),
        "top": int(region.get("y", 0)),
        "width": max(1, int(region.get("width", 1))),
        "height": max(1, int(region.get("height", 1))),
    }
    monitor = int(region.get("monitor") or 0)
    if monitor > 0 and monitors:
        # A single-monitor desktop has no monitors[1]; use what it has.
        info = monitors[monitor] if monitor < len(monitors) else monitors[min(1, len(monitors) - 1)]
        box["left"] += int(info["left"])
        box["top"] += int(info["top"])
    elif monitors:
        box["left"] += int(monitors[0].get("left", 0))
        box["top"] += int(monitors[0].get("top", 0))
    return box


def monitor_local(region: dict, monitors=None) -> dict:
    """Convert an absolute desktop region to monitor-relative MSS coordinates."""
    local = dict(region)
    monitor = int(region.get("monitor") or 0)
    if monitor > 0 and monitors:
        # A single-monitor desktop has no monitors[1]; use what it has.
        info = monitors[monitor] if monitor < len(monitors) else monitors[min(1, len(monitors) - 1)]
        local["x"] = int(region.get("x", 0)) - int(info["left"])
        local["y"] = int(region.get("y", 0)) - int(info["top"])
        local["monitor"] = monitor
    else:
        local["monitor"] = 0
    return local


def to_absolute(point, monitors=None, monitor: int = 0):
    """Convert stored monitor-relative points to absolute Windows coordinates."""
    x, y = int(point[0]), int(point[1])
    if monitor > 0 and monitors:
        # A single-monitor desktop has no monitors[1]; use what it has.
        info = monitors[monitor] if monitor < len(monitors) else monitors[min(1, len(monitors) - 1)]
        return x + int(info["left"]), y + int(info["top"])
    if monitors:
        return x + int(monitors[0].get("left", 0)), y + int(monitors[0].get("top", 0))
    return x, y


class Grabber:
    """یک نمونهٔ mss برای هر رشته/تِرِد."""

    def __init__(self):
        self._sct = None

    @property
    def sct(self):
        if self._sct is None:
            if mss is None:
                raise RuntimeError("mss نصب نیست")
            self._sct = mss.mss()
        return self._sct

    def monitors(self):
        return self.sct.monitors

    def grab(self, region: dict) -> np.ndarray:
        for attempt in range(3):
            try:
                box = to_box(region, self.monitors())
                shot = self.sct.grab(box)
                frame = np.asarray(shot)
                # MSS returns BGRA; OpenCV and the color detector expect BGR.
                return frame[:, :, :3].copy()
            except mss.exception.ScreenShotError:
                # Display changes can invalidate the cached Windows GDI handles.
                # Recreate them in this same worker thread; never reuse old pixels.
                if self._sct is not None:
                    self._sct.close()
                    self._sct = None
                if attempt == 2:
                    raise
                time.sleep(.1)
