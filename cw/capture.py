"""گرفتن ناحیهٔ صفحه با mss (BGR)."""
from __future__ import annotations

import numpy as np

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
        try:
            info = monitors[monitor]
            box["left"] += int(info["left"])
            box["top"] += int(info["top"])
        except Exception:
            pass
    return box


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
        box = to_box(region, self.monitors())
        shot = self.sct.grab(box)
        frame = np.asarray(shot)
        return frame[:, :, :3][:, :, ::-1].copy()
