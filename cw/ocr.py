"""خواندن ضریب و وضعیت صفحه با RapidOCR."""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

import numpy as np

NUMBER = re.compile(r"(\d+(?:[.,]\d+)?)")


def parse_amount(text):
    """Read an isolated amount input without rounding fractional stakes."""
    # The amount row has quick-bet buttons (1/2 and x2) next to the input, and
    # narrow layouts include the /2 control. OCR of the crop can merge them
    # into the readback ("5.00000000 /2 D X"); strip those controls first so
    # the stake itself stays the only number.
    field = str(text or '')
    field = re.sub(r'(?<!\d)1\s*[/÷]\s*2(?!\d)', ' ', field)
    field = re.sub(r'[/÷]\s*2(?!\d)', ' ', field)
    field = re.sub(r'(?<!\d)(?:[xX×]\s*2|2\s*[xX×])(?!\d)', ' ', field)
    tokens = NUMBER.findall(field)
    if len(tokens) != 1:
        return None
    try:
        value = Decimal(tokens[0].replace(',', '.'))
    except InvalidOperation:
        return None
    return value if value.is_finite() and value > 0 else None


def amount_matches(text, expected) -> bool:
    """Whether the stake field's text shows exactly this amount.

    Ignore stray words and trailing zeros, but never accept one number
    out of several possible amounts.
    """
    try:
        expected = Decimal(str(expected))
    except (InvalidOperation, TypeError, ValueError):
        return False
    if not expected.is_finite() or expected <= 0:
        return False
    return parse_amount(text) == expected


def parse_wallet(text):
    """Wallet balance from the header badge, e.g. '1 DOGE Wallet 9.1542246'.

    The badge crop also catches neighbouring numbers (a price, a multiplier),
    so the balance is found by its label first and by its decimal length
    second. Giving up on the whole read because of one stray number is what
    left a placed bet looking unsettled.
    """
    cleaned = str(text or '').replace(',', '.')
    match = re.search(r'wallet\s*[:：]?\s*(\d+\.\d+)', cleaned, re.I)
    if match:
        return float(match.group(1))
    for code in ('DOGE', 'TRX', 'USDT', 'BTC', 'ETH', 'LTC'):
        match = re.search(rf'{code}\s*[:：]?\s*(\d+\.\d+)', cleaned, re.I)
        if match:
            return float(match.group(1))
    decimals = [token for token in NUMBER.findall(cleaned) if '.' in token]
    if not decimals:
        return None
    # The balance carries more decimals than any other number in the badge.
    token = max(decimals, key=lambda item: len(item.split('.')[1]))
    value = float(token)
    return value if value > 0 else None


def _normalize_multiplier_ocr(text: str) -> str:
    """Repair look-alike glyphs OCR returns inside a multiplier card.

    The tiny history font often reads the digit 1 as l/I/| (``1.21x`` becomes
    ``1.2lx``) and 0 as O. Those mistakes used to make one card unreadable and
    with it the whole history row, stopping observation after a cycle.
    """
    cleaned = str(text or '').replace("×", "x").replace("X", "x").replace("٬", "")
    return cleaned.translate(str.maketrans({"l": "1", "I": "1", "|": "1",
                                            "O": "0", "o": "0"}))


def parse_multiplier(text: str):
    """فقط عددی را بپذیر که OCR کنار آن علامت ضریب دیده باشد."""
    if not text:
        return None
    cleaned = _normalize_multiplier_ocr(text)
    for match in re.finditer(r"(?<!\d)(\d{1,5}(?:[.,]\d{1,2})?)\s*x\b", cleaned, re.I):
        try:
            value = float(match.group(1).replace(",", "."))
        except ValueError:
            continue
        if 1.0 <= value <= 10000.0:
            return value
    return None


def parse_result_multiplier(text: str):
    """Read a single multiplier from a tightly cropped result area.

    OCR sometimes drops or corrupts the multiplication sign on this screen.
    Reject ambiguous text containing more than one number.
    """
    value = parse_multiplier(text)
    if value is not None:
        return value
    numbers = NUMBER.findall(_normalize_multiplier_ocr(str(text or "")))
    if len(numbers) != 1:
        return None
    try:
        value = float(numbers[0].replace(",", "."))
    except ValueError:
        return None
    return value if 1.0 <= value <= 10000.0 else None


def parse_copied_cashout(text: str):
    """Exact Auto cash out value from copied field or page text."""
    raw = str(text or '').strip()
    if not raw:
        return None
    single = re.fullmatch(r'(\d+(?:[.,]\d+)?)', raw)
    if single:
        try:
            value = float(single.group(1).replace(',', '.'))
        except ValueError:
            return None
        return value if 1.0 <= value <= 10000.0 else None
    # If Ctrl+A selected the page instead of the field, the copied text has
    # the label, the chance percentage, then the field value on its own line.
    match = re.search(
        r'auto\s*cash\s*out[\s\S]{0,160}?chance\s*\d+(?:[.,]\d+)?\s*%'
        r'[\s\S]{0,30}?(\d+(?:[.,]\d+)?)',
        raw, re.I)
    if not match:
        return None
    try:
        value = float(match.group(1).replace(',', '.'))
    except ValueError:
        return None
    return value if 1.0 <= value <= 10000.0 else None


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
        from rapidocr.main import RapidOCR

        # Separate default ONNX pools for detection/classification/recognition
        # oversubscribe the CPU and can miss the short between-round screen.
        self._engine = RapidOCR(params={
            "EngineConfig.onnxruntime.intra_op_num_threads": 2,
            "EngineConfig.onnxruntime.inter_op_num_threads": 1,
        })

    def read_boxes(self, img: np.ndarray):
        """Text with its box in image pixels: [(text, (x, y, w, h)), ...]."""
        if img is None or not getattr(img, "size", 0):
            return []
        try:
            result = self._engine(img, use_det=True, use_cls=False)
        except Exception:
            return []
        boxes = getattr(result, "boxes", None)
        texts = getattr(result, "txts", None)
        if boxes is None or texts is None:
            return []
        found = []
        for box, text in zip(boxes, texts):
            try:
                xs = [float(point[0]) for point in box]
                ys = [float(point[1]) for point in box]
            except (TypeError, ValueError, IndexError):
                continue
            found.append((str(text),
                          (min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))))
        return found

    def read_line(self, img: np.ndarray) -> str:
        return self.read(img, single_line=True)[0]

    def read(self, img: np.ndarray, *, single_line: bool = False):
        if img is None or not getattr(img, "size", 0):
            return "", []
        try:
            # RapidOCR keeps these flags between calls: always set both so a
            # fast result read cannot disable detection for the history chart.
            result = self._engine(img, use_det=not single_line, use_cls=not single_line)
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
