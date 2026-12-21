"""Discover the visible Nanogames layout and read its game chart."""
from __future__ import annotations

import re
from statistics import median

import cv2
import numpy as np

from .charts import _masks
from .ocr import parse_multiplier, parse_result_multiplier, parse_wallet, text_state


class HistoryNotVisible(ValueError):
    pass


def _named(boxes, text):
    return next((box for label, box in boxes if text in label.lower()), None)


def color_button_name(text):
    """Map the site's button label to the color used by Trendbal rules."""
    words = re.findall(r"[a-z]+", str(text).lower())
    if words and words[0] == 'bet':
        words = words[1:]
    aliases = {'red': 'red', 'green': 'green', 'yellow': 'yellow', 'moon': 'yellow'}
    return next((aliases[word] for word in words[:3] if word in aliases), None)


def _crop(image, x, y, width, height):
    return image[max(0, y):max(0, y + height), max(0, x):max(0, x + width)]


def history_row(image, count):
    """Find equally spaced marker dots and return their centers in screen order."""
    mask = np.logical_or.reduce(list(_masks(image).values())).astype(np.uint8)
    _, _, stats, centers = cv2.connectedComponentsWithStats(mask)
    dots = sorted((tuple(map(float, centers[i])) for i, (_, _, w, h, area) in enumerate(stats)
                   if i and 6 <= w <= 30 and .78 <= h / w <= 1.27 and .54 <= area / (w * h) <= .91),
                  key=lambda p: p[0])
    for _, y in dots:
        row = [x for x, dot_y in dots if abs(y - dot_y) <= 3]
        if len(row) != count:
            continue
        gaps = np.diff(row)
        if min(gaps) >= 24 and max(gaps) - min(gaps) <= max(5, median(gaps) * .14):
            return row, int(round(y)), float(median(gaps))
    return None


def read_history(image, count, reader):
    row = history_row(image, count)
    if not row:
        return []
    centers, y, gap = row
    result = []
    for x in centers:
        card = _crop(image, round(x + gap * .13), round(y - gap * .045),
                     round(gap * .78), round(gap * .25))
        if not card.size:
            return []
        enlarged = cv2.resize(card, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
        value = parse_multiplier(reader.read_line(enlarged))
        if value is None:
            # Retry a missed card without discarding the other five.
            retry = cv2.resize(card, None, fx=4, fy=4, interpolation=cv2.INTER_LINEAR)
            value = parse_multiplier(reader.read_line(retry))
        if value is None:
            return []
        result.append(value)
    return result


def read_result(image, reader):
    """Read the large chart label, excluding the scale and the graph trace."""
    if image is None or not image.size:
        return None, None, ''
    height, width = image.shape[:2]
    hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
    white = cv2.inRange(hsv, (0, 0, 200), (179, 65, 255))
    orange = cv2.inRange(hsv, (0, 145, 145), (27, 255, 255))
    groups = []
    for mask, is_orange in ((white, False), (orange, True)):
        _, _, stats, _ = cv2.connectedComponentsWithStats(mask)
        glyphs = [(int(x), int(y), int(w), int(h)) for x, y, w, h, area in stats[1:]
                  if 4 <= w <= width * .19 and 12 <= h <= height * .32
                  and w <= h * 2.3 and area >= w * h * .14]
        for _, y, _, h in glyphs:
            line = sorted((g for g in glyphs if abs(y + h - g[1] - g[3]) <= max(5, h * .25)),
                          key=lambda g: g[0])
            if len(line) < 3 or max(g[0] - p[0] - p[2] for p, g in zip(line, line[1:])) > h * 1.55:
                continue
            left = line[0][0]
            right = max(g[0] + g[2] for g in line)
            if abs((left + right) / 2 - width / 2) > width * .19:
                continue
            top = min(g[1] for g in line)
            bottom = max(g[1] + g[3] for g in line)
            groups.append((bottom - top, left, top, right, bottom, is_orange))
    for _, left, top, right, bottom, is_orange in sorted(set(groups), reverse=True):
        label = _crop(image, left - 12, top - 5, right - left + 24, bottom - top + 10)
        if not label.size:
            continue
        text = reader.read_line(label)
        state = text_state(text)
        if state == 'bang':
            return (parse_result_multiplier(text) if re.search(r'\d[.,]\d', text) else None), state, text
        if state == 'won':
            return parse_multiplier(text), state, text
        if not is_orange and re.fullmatch(r'\s*\d+[.,]\d+\s*[xX×]\s*', text):
            value = parse_multiplier(text)
            if value is not None:
                return value, 'run', text
    return None, None, ''


def detect_layout(frame, window, reader, mode, require_cashout, fallback_bet_points=None,
                  fallback_bet_point_monitor=None, fallback_reference_region=None):
    """Return only a layout with all regions required for the selected mode."""
    height, width = frame.shape[:2]
    boxes = reader.read_boxes(frame)
    bankroll = _named(boxes, 'bankroll')
    if not bankroll:
        raise HistoryNotVisible('ردیف تاریخچه پیدا نشد. بالای صفحهٔ بازی را در Edge نمایش دهید.')
    bx, by, bw, bh = bankroll
    trends = next((box for label, box in boxes if label.strip().lower() == 'trends'
                   and bx < box[0] < bx + width * .57 and abs(box[1] - by) < bh * 1.4), None)
    if not trends:
        raise HistoryNotVisible('نوار تاریخچه کنار Trends پیدا نشد')
    tx, _, tw, _ = trends
    hist_left = round(bx + bw + bh * .75)
    hist_right = round(tx - bh * 1.3)
    hist_top = max(0, round(by - bh * .75))
    hist_bottom = round(by + bh * 2.1)
    if hist_right <= hist_left:
        raise ValueError('عرض نوار تاریخچه کافی نیست')
    narrow_history = frame[hist_top:hist_bottom, hist_left:hist_right]
    values = next((samples for count in range(6, 3, -1)
                   if (samples := read_history(narrow_history, count, reader))), [])
    if not values:
        raise ValueError('عددهای تاریخچه در کادر شناسایی‌شده خوانده نشدند')

    def region(left, top, right, bottom):
        x, y = max(0, round(left)), max(0, round(top))
        return dict(monitor=window['monitor'], x=window['x'] + x, y=window['y'] + y,
                    width=min(width, round(right)) - x, height=min(height, round(bottom)) - y)

    chart_width = tx + tw - bx + bh * 3.8
    center = (bx - bh * 2.6 + tx + tw + bh) / 2
    wallet = _named(boxes, 'wallet')
    amount = _named(boxes, 'amount')
    cashout = _named(boxes, 'auto cash')
    if not wallet or not amount or (require_cashout and not cashout):
        raise ValueError('کیف پول، مبلغ یا فیلد Auto Cash Out پیدا نشد')
    wx, wy, ww, wh = wallet
    wallet_box = region(wx - wh * 6.4, wy - wh * .9, wx - wh * .9, wy + wh * 1.65)
    wallet_crop = _crop(frame, wallet_box['x'] - window['x'], wallet_box['y'] - window['y'],
                        wallet_box['width'], wallet_box['height'])
    if not wallet_crop.size or parse_wallet(reader.read(cv2.resize(wallet_crop, None, fx=2, fy=2))[0]) is None:
        raise ValueError('موجودی کیف پول در تصویر خوانده نشد')

    def field(box):
        x, y, _, h = box
        return region(x - h * .35, y + h * 1.2, x + h * 8.3, y + h * 3.35)

    lower = [(text.strip().lower(), box) for text, box in boxes
             if bx < box[0] < tx and box[1] > by + chart_width * .25]
    bet = next((box for text, box in lower if text == 'bet'), None)
    x2 = next((box for text, box in lower if re.fullmatch(r'(?:x|×)\s*2', text)), None)
    divisor = next((box for text, box in lower if text == '/2'), None)
    result = {
        'history_region': region(hist_left, hist_top, hist_right, hist_bottom),
        'history_scan_region': region(hist_left, hist_top - bh * 7, hist_right, hist_bottom + bh * 7),
        'history_count': len(values),
        'history_newest_first': False,
        'result_region': region(center - chart_width * .32, by + bh * .7,
                                center + chart_width * .32, by + chart_width * .41),
        'wallet_region': wallet_box,
        f'mode_regions.{mode}.amount_region': field(amount),
    }
    if cashout:
        result[f'mode_regions.{mode}.auto_cashout_region'] = field(cashout)
    if x2 and divisor:
        ax, ay, aw, ah = divisor
        dx, dy, dw, dh = x2
        result['x2_region'] = region(ax - 4, min(ay, dy) - 4, max(ax + aw, dx + dw) + 4,
                                     max(ay + ah, dy + dh) + 4)
    popup = _named([(text, box) for text, box in boxes if box[0] > tx + tw], 'trends')
    understanding = _named(boxes, 'understanding trend')
    if popup and understanding:
        px, py, pw, ph = popup
        ux, uy, _, _ = understanding
        result['colors_region'] = region(ux - ph, py + ph, px * 2 + pw - ux + ph, uy)
    if mode == 'classic':
        if not bet:
            raise ValueError('دکمهٔ Bet کلاسیک دیده نشد')
        x, y, w, h = bet
        result[f'mode_regions.{mode}.bet_button_region'] = region(
            x - chart_width * .19, y - h, x + w + chart_width * .19, y + h * 2.35)
    else:
        points = {}
        for label, box in lower:
            color = color_button_name(label)
            if color and color not in points:
                x, y, w, h = box
                points[color] = [window['x'] + round(x + w / 2), window['y'] + round(y + h / 2)]
        missing = [color for color in ('red', 'green', 'yellow') if color not in points]
        if missing:
            fallback = fallback_bet_points if isinstance(fallback_bet_points, dict) else {}
            if all(color in fallback for color in missing):
                reference = fallback_reference_region if isinstance(fallback_reference_region, dict) else {}
                old_monitor = int(fallback_bet_point_monitor or window['monitor'])
                if old_monitor != int(window['monitor']) or int(reference.get('monitor', old_monitor)) != old_monitor:
                    raise ValueError('جای دکمه‌های رنگی برای نمایشگر فعلی کالیبره نشده')
                dx = int(result['history_region']['x']) - int(reference.get('x', result['history_region']['x']))
                dy = int(result['history_region']['y']) - int(reference.get('y', result['history_region']['y']))
                for color in missing:
                    points[color] = [int(fallback[color][0]) + dx, int(fallback[color][1]) + dy]
                result['bet_point_monitor'] = old_monitor
            else:
                raise ValueError('سه دکمهٔ رنگی Trenball شناسایی نشدند')
        else:
            result['bet_point_monitor'] = window['monitor']
        result['bet_points'] = points
    return result, values
