"""خواندن ضریب و وضعیت صفحه با RapidOCR."""
from __future__ import annotations

import re

import numpy as np

NUMBER = re.compile(r"(\d+(?:[.,]\d+)?)")


def parse_multiplier(text: str):
    """ضریب را از متن OCR بیرون می‌کشد (مثلاً «2.14x»)."""
    if not text:
        return None
    cleaned = str(text).replace("×", "x").replace("X", "x").replace("٬", "")
    for match in NUMBER.finditer(cleaned):
        try:
            value = float(match.group(1).replace(",", "."))
        except ValueError:
            continue
        if 1.0 <= value <= 10000.0:
            return value
    return None


def text_state(text: str):
    """وضعیت صفحه از روی نوشته: bang یا won."""
    low = str(text or "").lower()
    if "won" in low:
        return "won"
    for word in ("bang", "crash", "flew", "fled"):
        if word in low:
            return "bang"
    return None


class Reader:
    """پوشش نازک RapidOCR نسخهٔ ۳."""

    def __init__(self):
        from rapidocr import RapidOCR

        self._engine = RapidOCR()

    def read(self, img: np.ndarray):
        try:
            result = self._engine(img)
        except Exception:
            return "", []
        texts, scores = [], []
        txts = getattr(result, "txts", None)
        if txts:
            texts = [str(t) for t in txts]
            raw_scores = getattr(result, "scores", None)
            if raw_scores is not None:
                scores = [float(s) for s in raw_scores]
        else:
            try:
                for item in result:
                    if len(item) >= 3:
                        texts.append(str(item[1]))
                        scores.append(float(item[2]))
            except Exception:
                pass
        return " ".join(texts), scores
