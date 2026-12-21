"""خواندن زندهٔ نمودار ۶ ضریب آخر و نمودار رنگ‌ها.

ترتیب هر دو نمودار در سایت: ستونِ چپ قدیمی‌ترین و ستونِ راست جدیدترین است؛
ضریب تازه به راست اضافه می‌شود و بعد قدیمی‌ترین از چپ حذف می‌شود.
"""
from __future__ import annotations

import cv2
import numpy as np

WINDOW = 30
MIN_AREA = 15
# رنگ نقطهٔ سایت → رنگ قانونِ ربات
ALIAS = {"red": "red", "orange": "red", "yellow": "yellow", "green": "green"}


def card_shift(previous, current) -> int:
    """چند کارت تازه به سمت راست اضافه شده است؛ ۰ یعنی هم‌پوشانی پیدا نشد.

    وقتی خواندن چارت چند ثانیه شکست می‌خورد، پنجرهٔ شش‌تایی چند دور جلو
    می‌رود. این تابع هم‌پوشانی را پیدا می‌کند تا ربات به‌جای توقف، خودش را
    همگام کند. یک مقدارِ اشتباهِ OCR در رقم‌های هم‌پوشان نباید کل تشخیص را
    از کار بیندازد؛ برای همین یک خطای تکی در هم‌پوشانی‌های بلند نادیده گرفته
    می‌شود.
    """
    previous = [float(value) for value in previous or ()]
    current = [float(value) for value in current or ()]
    if not previous or not current:
        return 0
    best = None
    for offset in range(1, len(previous)):
        overlap = min(len(previous) - offset, len(current))
        if overlap < 2:
            continue
        left = previous[offset:offset + overlap]
        right = current[:overlap]
        mismatches = sum(abs(a - b) > 0.011 for a, b in zip(left, right))
        matches = overlap - mismatches
        if mismatches == 0:
            score = (matches, 0, -offset)
        elif mismatches == 1 and overlap >= 3:
            score = (matches, -1, -offset)
        else:
            continue
        if best is None or score > best[0]:
            best = (score, offset)
    return best[1] if best else 0


def same(a, b) -> bool:
    """فقط مقدار ضریب را مقایسه می‌کند (تشخیص رنگ ممکن است کمی فرق کند)."""
    return abs(float(a[0]) - float(b[0])) <= 0.011


def align_pairs(pairs, last):
    """اگر چارت از جدید به قدیم باشد، آن را با آخرین نتیجهٔ دیده‌شده هم‌تراز می‌کند."""
    if last is None or len(pairs) < 2:
        return pairs
    if same(pairs[0], last) and not same(pairs[-1], last):
        return list(reversed(pairs))
    return pairs


def sync_history(seq, pairs, last=None, newest_first: bool | None = None) -> bool:
    """چارت منبع حقیقت است؛ فقط نتیجه‌های تازه را به دنباله اضافه می‌کند."""
    if not pairs:
        return False
    if newest_first is None:
        pairs = align_pairs(pairs, last)
    elif newest_first:
        pairs = list(reversed(pairs))
    start = 0
    if last is not None:
        for index in range(len(pairs) - 1, -1, -1):
            if same(pairs[index], last):
                start = index + 1
                break
    changed = False
    for value, color in pairs[start:]:
        seq.append((value, color))
        changed = True
    if changed:
        del seq[:-WINDOW]
    return changed


def _masks(img: np.ndarray):
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    hue, sat, val = cv2.split(hsv)
    return {
        "red": ((hue <= 8) | (hue >= 172)) & (sat >= 110) & (val >= 70),
        "orange": (hue >= 9) & (hue <= 18) & (sat >= 120) & (val >= 110),
        "yellow": (hue >= 19) & (hue <= 38) & (sat >= 110) & (val >= 100),
        "green": (hue >= 40) & (hue <= 95) & (sat >= 80) & (val >= 55),
    }


def _color_at(masks, x: int, y: int, w: int, h: int):
    best, best_area = None, 0
    for name, mask in masks.items():
        area = int(mask[y:y + h, x:x + w].sum())
        if area > best_area:
            best, best_area = name, area
    return best, best_area


def colors_in_cells(img: np.ndarray, count: int):
    """رنگِ هر ستونِ نمودار رنگ‌ها را از چپ (قدیمی‌تر) به راست (جدیدتر) برمی‌گرداند.

    در هر ستون، پایین‌ترین نقطه رنگِ همان ضریب است؛ پس آخرین ضریبِ بسته‌شده
    پایین‌ترین نقطهٔ راست‌ترین ستون است.
    """
    if img is None or count <= 0 or getattr(img, "size", 0) == 0:
        return []
    masks = _masks(img)
    combined = np.zeros(img.shape[:2], np.uint8)
    for mask in masks.values():
        combined |= mask.astype(np.uint8)
    total, _labels, stats, centroids = cv2.connectedComponentsWithStats(combined, 8)
    dots, widths = [], []
    for index in range(1, total):
        x, y, w, h, area = stats[index]
        if area < MIN_AREA:
            continue
        best, _area = _color_at(masks, x, y, w, h)
        if best is None:
            continue
        cx, cy = centroids[index]
        dots.append((float(cx), float(cy), ALIAS.get(best, best)))
        widths.append(max(w, h))
    if not dots:
        return _band_colors(img, count)
    dots.sort(key=lambda dot: dot[0])
    tolerance = max(4.0, float(np.median(widths)) * 0.6)
    columns = [[dots[0]]]
    for dot in dots[1:]:
        if dot[0] - columns[-1][-1][0] <= tolerance:
            columns[-1].append(dot)
        else:
            columns.append([dot])
    colors = [max(column, key=lambda dot: dot[1])[2] for column in columns]
    return colors[-count:] if count > 0 else colors


def _band_colors(img: np.ndarray, count: int):
    """پشتیبان: صفحه به count نوارِ عمودی تقسیم می‌شود و رنگِ غالبِ هر نوار را برمی‌گرداند."""
    if img is None or count <= 0 or getattr(img, "size", 0) == 0:
        return []
    masks = _masks(img)
    width = img.shape[1]
    colors = []
    for index in range(count):
        left = int(width * index / count)
        right = max(left + 1, int(width * (index + 1) / count))
        band = {name: mask[:, left:right] for name, mask in masks.items()}
        best, best_area = None, 0
        for name, mask in band.items():
            area = int(mask.sum())
            if area > best_area:
                best, best_area = name, area
        colors.append(ALIAS.get(best, best) if best_area >= 20 else None)
    return colors
