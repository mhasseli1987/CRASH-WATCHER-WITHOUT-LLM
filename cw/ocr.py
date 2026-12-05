"""خواندن ضریب و وضعیت صفحه با RapidOCR."""
from __future__ import annotations

import re

import numpy as np

NUMBER = re.compile(r"(\d+(?:[.,]\d+)?)")


def parse_multiplier(text: str):
    """فقط عددی را بپذیر که OCR کنار آن علامت ضریب دیده باشد."""
    if not text:
        return None
    cleaned = str(text).replace("×", "x").replace("X", "x").replace("٬", "")
    for match in re.finditer(r"(?<!\d)(\d{1,5}(?:[.,]\d{1,2})?)\s*x\b", cleaned, re.I):
        try:
            value = float(match.group(1).replace(",", "."))
        except ValueError:
            continue
        if 1.0 <= value <= 10000.0:
            return value
    return None


def parse_multipliers(text: str, limit: int = 6):
    """همهٔ ضریب‌های نمودار را به ترتیب خواندن برمی‌گرداند (تا limit مورد)."""
    values = []
    cleaned = str(text or "").replace("٬", "").replace("،", "")
    for match in NUMBER.finditer(cleaned):
        try:
            value = float(match.group(1).replace(",", "."))
        except ValueError:
            continue
        if 1.0 <= value <= 10000.0:
            values.append(value)
    return values[-limit:] if limit > 0 else values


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
        if img is None or not getattr(img, "size", 0):
            return "", []
        try:
            result = self._engine(img)
        except Exception:
            return "", []
        texts, scores = [], []
        txts = getattr(result, "txts", None)
        raw_scores = getattr(result, "scores", None)
        if txts is not None:
            texts = [str(t) for t in txts]
            if raw_scores is not None:
                scores = [float(s) for s in raw_scores]
        elif isinstance(result, (tuple, list)):
            # RapidOCR may return (boxes, texts, scores) or a list of detections.
            if (len(result) == 3 and isinstance(result[1], (tuple, list))
                    and isinstance(result[2], (tuple, list))):
                try:
                    candidate_texts = [str(t) for t in result[1]]
                    candidate_scores = [float(s) for s in result[2]]
                except (TypeError, ValueError):
                    candidate_texts, candidate_scores = [], []
                if candidate_texts and len(candidate_texts) == len(candidate_scores):
                    texts, scores = candidate_texts, candidate_scores
                else:
                    texts, scores = _detection_texts(result)
            else:
                texts, scores = _detection_texts(result)
        return " ".join(texts), scores


def _detection_texts(result):
    texts, scores = [], []
    for item in result:
        if isinstance(item, (tuple, list)) and len(item) >= 3:
            try:
                texts.append(str(item[1]))
                scores.append(float(item[2]))
            except (TypeError, ValueError):
                continue
    return texts, scores
