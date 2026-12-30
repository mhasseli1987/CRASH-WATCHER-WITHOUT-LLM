"""موتور پایش: خواندن ضریب، تشخیص BANG / YOU WON و اجرای قانون‌ها."""
from __future__ import annotations

import time
import json
import traceback
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import cv2
import numpy as np
from PySide6.QtCore import QThread, Signal

from .batch import Batch
from .capture import Grabber, monitor_local, to_absolute
from .charts import sync_history, colors_in_cells, card_shift
from .clicker import (click_point, copy_field_text, focus_game_window, scroll_up,
                      set_numeric_value)
from .window import capture_game_window, place_game_window
from .forecast import Forecaster
from .color_forecast import ColorForecaster, COLOR_FA, reduce_yellow_risk

from .ocr import (Reader, amount_matches, parse_copied_cashout,
                  parse_result_multiplier, parse_multipliers, text_state,
                  parse_amount, parse_wallet)
from .stakes import StakeProgression
from .rules import Decision, classify, evaluate
from .screen_calibration import HistoryNotVisible, detect_layout, read_history, read_result, color_button_name
from .settings import ROOT

CAL_DIR = ROOT / "calibration"
CAL_META = CAL_DIR / "meta.json"
# Layout the shipped bang/normal/won frames were captured with (403x220 box).
LEGACY_RESULT_REGION = {"x": 274, "y": 363, "width": 403, "height": 220}
THUMB = (64, 32)
MATCH_MIN = 0.82
BET_BUTTON_MIN = 0.58
BET_BUTTON_MARGIN = 0.06
TRENBAL_RESULT_TIMEOUT = 180.0
# How many times one entry may be re-staged before the session gives up on it.
STAGING_ATTEMPTS = 6
# A wallet delta smaller than this is noise, not money that moved. OCR drops
# the last digit of the balance now and then; that jitter must not stop a bet
# from ever looking settled.
BALANCE_EPS = 1e-5
# Seconds with an unmoved wallet before the bet button decides if a bet exists.
STUCK_AFTER = 45.0
# Let the game apply the cash-out and stake fields before sending the Bet click.
BET_CLICK_DELAY = 0.5
# Do not keep a pre-bet entry open indefinitely when the wallet OCR is unreadable.
PREBET_WALLET_TIMEOUT = 15.0
# Auto-cashout should settle promptly; cap an active Classic round with no readable result.
CLASSIC_RESULT_TIMEOUT = 180.0
# The site's own button labels: a queued bet can be cancelled, an empty one is a bet.
BET_QUEUED_WORDS = ('cancel', 'cacel', 'cance', 'canel')
BET_OPEN_WORDS = ('bet',)
STATE_OF = {"normal": "run", "bang": "bang", "won": "won"}
# The site resizes the chart between rounds, so the bet panel moves about
# 100 px. The stake and cash-out fields are found by their labels, and only
# the stored rectangle is a fallback.
FIELD_LABEL_TOP = .55      # share of the window that holds the bet panel
FIELD_LABEL_WIDTH = .6     # the bet panel is on the left; the bet table is not
FIELD_LABEL_GAP = 26       # label bottom to the input's centre line
FIELD_READBACK = (150, 28)  # size of the value crop used to read it back
# The stake input is narrower: further right sit the 1/2 and x2 quick buttons,
# whose digits OCR would otherwise merge into the stake readback.
AMOUNT_READBACK = (130, 28)


class StakeMismatch(ValueError):
    """The displayed stake is unsafe to submit."""


def _thumb(img: np.ndarray) -> np.ndarray:
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    return cv2.resize(gray, THUMB, interpolation=cv2.INTER_AREA).astype("float32")


def _score(a: np.ndarray, b: np.ndarray) -> float:
    a = (a - a.mean()) / (a.std() + 1e-6)
    b = (b - b.mean()) / (b.std() + 1e-6)
    return float((a * b).mean())


def _button_label(img):
    mask = cv2.inRange(img, (190, 190, 190), (255, 255, 255))
    x, y, width, height = cv2.boundingRect(mask)
    if not width or not height:
        return None
    return cv2.resize(mask[y:y + height, x:x + width], (100, 32)).astype("float32")


def _calibration_meta() -> dict:
    """Regions each state template was captured with, when recorded."""
    try:
        data = json.loads(CAL_META.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _rebase_template(img, source, region):
    """Crop a stored template down to the current result_region, or None."""
    try:
        dx = int(region.get("x", 0)) - int(source.get("x", 0))
        dy = int(region.get("y", 0)) - int(source.get("y", 0))
        width = int(region.get("width") or 0)
        height = int(region.get("height") or 0)
    except (TypeError, ValueError):
        return None
    if width <= 0 or height <= 0 or dx < 0 or dy < 0:
        return None
    if dx + width > img.shape[1] or dy + height > img.shape[0]:
        return None
    return img[dy:dy + height, dx:dx + width]


class Engine(QThread):
    reading = Signal(float, str)          # ضریب، حالت
    round_result = Signal(float, str)     # ضریب پایان دور، رنگ
    decision = Signal(str, str, float)    # عنوان قانون، رنگ، هدف کش‌اوت
    message = Signal(str)
    history_seen = Signal(list)          # آخرین ۶ ضریبِ خوانده‌شده از چارت‌ها
    screen_fixed = Signal(str)

    def __init__(self, store, mode: str, parent=None, *, auto_fix=False, fix_only=False):
        super().__init__(parent)
        self.store = store
        self.mode = mode
        self.auto_fix = auto_fix or fix_only
        self.fix_only = fix_only
        self._stop = False
        self._templates = {}
        self._templates_at = 0.0
        self._bet_button_templates = None
        self._last_bet_round = -10**6
        self._chart_image = None
        self._chart_values = []
        self._pending_entry = None
        self._wait_reason = None
        self._wait_at = 0.0
        self.forecaster = Forecaster(self.store)
        self.color_forecaster = ColorForecaster(self.store) if mode == "turnbal" else None
        self._shown_color_forecast = None
        self._forecast_warned = False
        self._forecast_measured = False  # the click delay was already logged for this prediction
        self._cashout_for = None   # cash-out target already written to the site
        self._balance = None       # last readable wallet balance
        self._exit_reason = None   # why the loop ended; recorded when it does
        self._classic_labels = None
        self._field_labels = {}
        self._verified_amount = None

    def stop(self) -> None:
        self._stop = True

    @property
    def restart_limit(self):
        if not self._stop and not self.fix_only and self._exit_reason in ('stop_loss', 'take_profit'):
            return self._exit_reason
        return None

    # ── قالب‌های کالیبراسیون ──────────────────────────────────────────────
    def _load_templates(self):
        now = time.monotonic()
        if self._templates and now - self._templates_at < 2.0:
            return self._templates
        self._templates_at = now
        templates = {}
        region = self.store.get('result_region') or {}
        meta = _calibration_meta()
        for key in ("normal", "bang", "won"):
            path = CAL_DIR / f"{key}.png"
            if not path.exists():
                continue
            img = cv2.imread(str(path))
            if img is None:
                continue
            width = int(region.get('width') or 0)
            height = int(region.get('height') or 0)
            if (img.shape[1], img.shape[0]) != (width, height):
                # The frame was captured for another crop: rebase it onto the
                # current region instead of discarding a usable calibration.
                saved = meta.get(key) if isinstance(meta.get(key), dict) else LEGACY_RESULT_REGION
                source = dict(saved, width=img.shape[1], height=img.shape[0])
                img = _rebase_template(img, source, region)
                if img is None:
                    continue  # Calibration from an unrelated crop is not evidence.
            templates[key] = _thumb(img)
        self._templates = templates
        return templates

    def _match_state(self, img: np.ndarray):
        templates = self._load_templates()
        if not templates:
            return None
        current = _thumb(img)
        best_key, best = None, MATCH_MIN
        for key, template in templates.items():
            if template.shape != current.shape:
                continue
            score = _score(current, template)
            if score >= best:
                best_key, best = key, score
        return STATE_OF.get(best_key) if best_key else None

    def _match_bet_button(self, img: np.ndarray):
        """Return running/ready only when the selected button matches a sample."""
        if img is None or not img.size:
            return None
        if self._bet_button_templates is None:
            assets = Path(__file__).resolve().parent / "assets"
            self._bet_button_templates = {}
            for key, filename in (("running", "bet_next_round.png"), ("ready", "bet_ready.png")):
                template = cv2.imread(str(assets / filename), cv2.IMREAD_GRAYSCALE)
                if template is not None:
                    self._bet_button_templates[key] = template
        if len(self._bet_button_templates) != 2:
            return None
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
        scores = {}
        for key, template in self._bet_button_templates.items():
            resized = cv2.resize(gray, (template.shape[1], template.shape[0]), interpolation=cv2.INTER_AREA)
            score = cv2.matchTemplate(resized, template, cv2.TM_CCOEFF_NORMED)
            scores[key] = float(score[0, 0])
        best, second = sorted(scores.items(), key=lambda item: item[1], reverse=True)[:2]
        if best[1] < BET_BUTTON_MIN or best[1] - second[1] < BET_BUTTON_MARGIN:
            return None
        return best[0]

    # ── چارت‌های زنده ───────────────────────────────────────────────────────
    def _read_charts(self, grabber, reader):
        """نمودار ۶ ضریب آخر و نمودار رنگ‌ها را از صفحه می‌خواند."""
        limit = int(self.store.get("history_count", 6) or 6)
        values = []
        scan = self.store.get("history_scan_region")
        region = scan or self.store.get("history_region")
        if region and int(region.get("width") or 0) > 0:
            try:
                image = grabber.grab(region)
                if self._chart_image is not None and np.array_equal(image, self._chart_image):
                    values = list(self._chart_values)
                else:
                    if scan:
                        values = read_history(image, limit, reader)
                    else:
                        enlarged = cv2.resize(image, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
                        text, _scores = reader.read(enlarged)
                        values = parse_multipliers(text, limit)
                    if values:
                        self._chart_image = image.copy()
                        self._chart_values = list(values)
            except Exception as exc:
                self._waiting('history_capture_error', f'خطای خواندن تاریخچه: {exc}',
                              error=type(exc).__name__)
        if not values:
            return []
        color_region = self.store.get("colors_region")
        if self.mode == "turnbal" and color_region:
            try:
                color_image = grabber.grab(color_region)
                colors = colors_in_cells(color_image, len(values))
            except Exception as exc:
                self._waiting('color_chart_error', f'خطای خواندن جدول رنگ: {exc}',
                              error=type(exc).__name__)
                return []
            if len(colors) != len(values) or any(color not in ("red", "green", "yellow") for color in colors):
                return []
            return list(zip(values, colors))
        red_thr, yellow_thr = self._thresholds()
        pairs = []
        for value in values:
            # Trend chart columns are streaks, not one column per result.
            pairs.append((value, classify(value, red_thr, yellow_thr)))
        return pairs

    # ── کمک‌ها ────────────────────────────────────────────────────────────
    def _enabled(self, key: str) -> bool:
        return self.store.enabled(self.mode, key)

    def _thresholds(self):
        red = float(self.store.get("thresholds.red", 2.0))
        yellow = float(self.store.get("thresholds.yellow", 10.0))
        return red, yellow

    def _result_image(self, grabber):
        """End-of-round crop; a missing region must not stop a live run."""
        region = self.store.get('result_region')
        return grabber.grab(region) if region else None

    def _chart_result(self, grabber, reader):
        image = self._result_image(grabber)
        if self.store.get('screen_result_auto'):
            return read_result(image, reader)
        text, _ = reader.read(image, single_line=True)
        value = parse_result_multiplier(text)
        state = text_state(text)
        if state is None and isinstance(image, np.ndarray) and image.size:
            state = self._match_state(image)
        return value, state or ('run' if value is not None else None), text

    def _button_region(self, color=None):
        if self.mode == "turnbal" and color:
            point = (self.store.get("bet_points", {}) or {}).get(color)
            if point:
                # Read the selected button itself. The shared legacy region can
                # land between Trenball's three buttons after the page resizes.
                return dict(monitor=int(self.store.get("bet_point_monitor", 1)),
                            x=int(point[0]) - 90, y=int(point[1]) - 24,
                            width=180, height=48)
        return self.store.get(f"mode_regions.{self.mode}.bet_button_region") or self.store.get("bet_button_region")

    def _classic_button_region(self, grabber):
        """Locate the site's enabled Bet or Bet (Next round) button."""
        window = self.store.get("edge_window")
        if self.mode != "classic" or not window:
            return None
        monitors = grabber.monitors()
        region = monitor_local(dict(window, monitor=window.get('monitor', 1)), monitors)
        region["y"] += region["height"] // 2
        region["height"] -= region["height"] // 2
        region["width"] = int(region["width"] * FIELD_LABEL_WIDTH)
        frame = grabber.grab(region)
        if frame is None or not frame.size:
            return None
        if self._classic_labels is None:
            assets = Path(__file__).resolve().parent / "assets"
            self._classic_labels = [
                _button_label(cv2.imread(str(assets / name)))
                for name in ("bet_ready.png", "bet_next_round.png")
                if (assets / name).is_file()
            ]
        hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
        mask = cv2.inRange(hsv, (35, 100, 105), (95, 255, 255))
        _, _, components, _ = cv2.connectedComponentsWithStats(mask)
        candidates = []
        for x, y, width, height, area in components[1:]:
            if not (width >= 100 and 3 <= width / height <= 12
                    and area >= width * height * .65):
                continue
            label = _button_label(frame[y:y + height, x:x + width])
            if label is not None and any(_score(label, known) >= .48
                                         for known in self._classic_labels if known is not None):
                candidates.append(dict(region, x=region["x"] + int(x), y=region["y"] + int(y),
                                       width=int(width), height=int(height)))
        return candidates[0] if len(candidates) == 1 else None

    def _button_text(self, grabber, reader, color=None) -> str:
        """What the bet button says right now (its own label is the proof)."""
        region = self._button_region(color)
        if not region:
            return ''
        image = grabber.grab(region)
        if image is None or not getattr(image, 'size', 0):
            return ''
        enlarged = cv2.resize(image, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
        if self.mode == 'turnbal' and self.store.get('screen_result_auto') and color:
            label = reader.read_line(enlarged[12:-12]).lower()
            if label.strip() in ('bet red', 'bet green', 'bet moon', 'bet yellow') or 'cancel' in label or 'next' in label:
                return label
        return reader.read(enlarged)[0].lower()

    def _bet_state(self, grabber, reader, color=None):
        """queued (a bet is in), open (the button would place one), or None.

        This is how a click that the site never took is told apart from a bet
        that is still waiting for its round: the button shows a cancel action
        only while a bet is queued.
        """
        if self.mode == "classic" and self.store.get("edge_window"):
            return "open" if self._classic_button_region(grabber) else None
        text = self._button_text(grabber, reader, color)
        if not text:
            return None
        if any(word in text for word in BET_QUEUED_WORDS):
            return 'queued'
        if any(word in text for word in BET_OPEN_WORDS):
            return 'open'
        return None

    def _click(self, color: str, grabber) -> bool:
        if self._stop:
            return False
        if not bool(self.store.get("live_bets", True)):
            self.message.emit("ارسال کلیک خاموش است")
            return False
        try:
            monitor = int(self.store.get("bet_point_monitor", 1))
            if self.mode == "classic" and self.store.get("edge_window"):
                region = self._classic_button_region(grabber) if focus_game_window() else None
                if not region:
                    self._waiting("waiting_bet_button", "منتظر نمایش دکمهٔ فعال Bet")
                    return False
                point = (region["x"] + region["width"] // 2, region["y"] + region["height"] // 2)
                monitor = region["monitor"]
            else:
                point = (self.store.get("classic_bet_point") if self.mode == "classic"
                         else (self.store.get("bet_points", {}) or {}).get(color))
                if not point:
                    self._say("محل دکمه تنظیم نشده")
                    return False
            if self._stop:
                return False
            x, y = to_absolute(point, grabber.monitors(), monitor)
            time.sleep(BET_CLICK_DELAY)
            if self._stop:
                return False
            click_point(x, y, bool(self.store.get("click_restore_cursor", True)))
            return True
        except Exception as exc:
            self.message.emit(f"کلیک ناموفق: {exc}")
            self._record('click_failed', error=str(exc))
            return False

    def _record(self, event, **data):
        record = dict(time=time.time(), mode=self.mode, event=event)
        record.update(data)
        with (ROOT / "session-events.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")

    def _place_game_window(self) -> None:
        """پنجرهٔ Edge را به جای کالیبره‌شده برمی‌گرداند."""
        saved = self.store.get('edge_window')
        if isinstance(saved, dict) and int(saved.get('width') or 0) > 0:
            placed = place_game_window(saved)
            self._record('edge_window_placed', ok=placed,
                         **{key: int(saved.get(key, 0))
                            for key in ('x', 'y', 'width', 'height')})
            if not placed:
                self._say('جای پنجرهٔ Edge با مقدار ذخیره‌شده هماهنگ نشد')
            return
        captured = capture_game_window()
        if captured:
            # اولین اجرا: وضعیت فعلی ملاک می‌شود و از این به بعد همان.
            self.store.set('edge_window', captured)
            self.store.save()
            self._record('edge_window_saved', **captured)

    def _say(self, text: str) -> None:
        """Emit a status line and keep it in the event log.

        A run that ends must leave a reason behind: 'no error' is not a state
        the log can be read in.
        """
        self.message.emit(text)
        try:
            self._record('message', text=text)
        except Exception:
            pass

    def _waiting(self, reason, message, **data):
        now = time.monotonic()
        if reason != self._wait_reason or now - self._wait_at >= 5:
            self._wait_reason, self._wait_at = reason, now
            self._record('waiting', reason=reason, **data)
            self.message.emit(message)

    @staticmethod
    def _box_text(grabber, reader, region, left_only=False, matches=None,
                  numeric=None) -> str:
        """OCR of one monitor-relative region, enlarged like the site fields."""
        if not region:
            return ''
        image = grabber.grab(region)
        if image is None or not getattr(image, 'size', 0):
            return ''
        if left_only:
            width = int(image.shape[1] * .45) or image.shape[1]
            image = image[:, :width]
        read_line = getattr(reader, 'read_line', None)
        if matches is not None and callable(read_line):
            # The currency icon sits before the amount and can merge with its digits.
            numeric_crop = image[:, 15:] if not left_only and image.shape[1] > 45 else image
            quick = cv2.resize(numeric_crop, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
            text = read_line(quick)
            if matches(text):
                return text
            # A readable but mismatched value (OCR merges 1.71 into 1.7) does
            # not need a slow full detection pass; the caller verifies exactly
            # through the browser's copied field text.
            if numeric is not None and numeric(text) is not None:
                return text
        enlarged = cv2.resize(image, None, fx=6, fy=6, interpolation=cv2.INTER_CUBIC)
        return reader.read(enlarged)[0]

    def _field_anchor(self, grabber, reader, key):
        """Point and read-back box of a site field, found by its label.

        Returns (point, region) in monitor-relative pixels, or None. The chart
        is resized between rounds, so the bet panel sits about 100 px lower in
        one state; a stored rectangle then crops empty pixels and the value
        can never be verified.
        """
        window = self.store.get('edge_window')
        if not isinstance(window, dict) or int(window.get('width') or 0) <= 0:
            return None
        box = {'monitor': int(window.get('monitor', 1)), 'x': int(window['x']),
               'y': int(window['y']), 'width': int(window['width']),
               'height': int(window['height'])}
        grab = getattr(grabber, 'grab', None)
        boxes_of = getattr(reader, 'read_boxes', None)
        if not callable(grab) or not callable(boxes_of):
            return None
        monitors = getattr(grabber, 'monitors', None)
        if callable(monitors):
            box = monitor_local(box, monitors())
        frame = grab(box)
        if not isinstance(frame, np.ndarray) or not frame.size:
            return None
        height, width = frame.shape[:2]
        words = ('amount',) if key == 'amount' else ('auto', 'cash')
        right = int(width * FIELD_LABEL_WIDTH)
        top = int(height * FIELD_LABEL_TOP)
        band = frame[top:, :right]
        cached = self._field_labels.get(key)
        position = None
        if cached is not None:
            label, previous_x = cached
            left = max(0, previous_x - 20)
            right = min(right, previous_x + label.shape[1] + 20)
            search = band[:, left:right]
            if all(a >= b for a, b in zip(search.shape[:2], label.shape)):
                search = cv2.cvtColor(search, cv2.COLOR_BGR2GRAY)
                scores = cv2.matchTemplate(search, label, cv2.TM_CCOEFF_NORMED)
                _, score, _, (x, y) = cv2.minMaxLoc(scores)
                if score >= .95:
                    position = (left + x, y + label.shape[0])
        if position is None:
            setting = 'amount_region' if key == 'amount' else 'auto_cashout_region'
            calibrated = self.store.get(f'mode_regions.{self.mode}.{setting}')
            searches = [(0, band.shape[1], 1)]
            if calibrated and calibrated.get('monitor', 1) == box['monitor']:
                x = int(calibrated['x']) - box['x']
                searches.insert(0, (max(0, x - 45), min(band.shape[1], x + 120), 2))
            for start, end, scale in searches:
                search = band[:, start:end]
                if not search.size:
                    continue
                if scale > 1:
                    search = cv2.resize(search, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
                for text, (left, by, bw, bh) in boxes_of(search):
                    clean = ' '.join(str(text).lower().split())
                    if not all(word in clean for word in words):
                        continue
                    x = start + int(left / scale)
                    y = int(by / scale)
                    end_x = start + int((left + bw) / scale)
                    end_y = int((by + bh) / scale)
                    crop = band[y:end_y, x:end_x]
                    if crop.size:
                        label = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
                        if label.std() > 5:
                            self._field_labels[key] = (label, x)
                    position = (x, end_y)
                    break
                if position is not None:
                    break
        if position is None:
            return None
        x, bottom = position
        y = box['y'] + top + bottom + FIELD_LABEL_GAP
        point = (box['x'] + x + 40, y)
        width = AMOUNT_READBACK[0] if key == 'amount' else FIELD_READBACK[0]
        region = {'monitor': box['monitor'], 'x': box['x'] + x - 10, 'y': y - 12,
                  'width': width, 'height': FIELD_READBACK[1]}
        return point, region

    def _set_cashout(self, target, grabber, reader):
        """Auto cash out for this mode; the field moves between game tabs."""
        if self._stop or not self.store.get('live_bets', True):
            return False
        anchor = self._field_anchor(grabber, reader, 'cashout')
        if anchor:
            point, region = anchor
        else:
            region = (self.store.get(f"mode_regions.{self.mode}.auto_cashout_region")
                      or self.store.get("classic_auto_cashout_region"))
            if not region:
                self._record('cashout_region_missing')
                return False
            point = (region['x'] + region['width'] // 3,
                     region['y'] + region['height'] // 2)
        return self._type_cashout(target, grabber, reader, point, region, dynamic=bool(anchor))

    def _type_cashout(self, target, grabber, reader, point, region, dynamic=False):
        """Type the target and read it back; one unreadable pass is retried."""
        verified = False
        source = 'ocr'
        value = None
        for attempt in range(2):
            if self._stop:
                return False
            if attempt and dynamic:
                located = self._field_anchor(grabber, reader, 'cashout')
                if located is None:
                    break
                point, region = located
            x, y = to_absolute(point, grabber.monitors(), int(region.get('monitor', 1)))
            set_numeric_value(x, y, target)
            for _read in range(3):
                value = self._read_cashout(grabber, reader, region, target)
                if value is not None and abs(value - target) < .005:
                    verified = True
                    break
                time.sleep(.15)
            if verified:
                break
            # Tightly rendered digits such as 1.71 can be read as 1.7 by OCR;
            # the browser's copied field text gives the exact value.
            copied = self._clipboard_cashout(x, y)
            if copied is not None:
                value = copied
                if abs(copied - target) < .005:
                    verified = True
                    source = 'clipboard'
                    break
        self._record('auto_cashout_setting', target=target, readback=value,
                     verified=verified, source=source)
        return verified

    @staticmethod
    def _clipboard_cashout(x, y):
        try:
            copied = copy_field_text(x, y)
        except Exception:
            return None
        return parse_copied_cashout(copied)

    @staticmethod
    def _clipboard_amount(x, y):
        try:
            copied = copy_field_text(x, y)
        except Exception:
            return None
        return parse_amount(copied)

    @classmethod
    def _read_cashout(cls, grabber, reader, region, target):
        """Read the Auto cash out field back from the page.

        OCR misses the small value when the whole wide field is cropped; the
        value sits at its left edge, so only that part is enlarged.
        """
        def matches(text):
            value = parse_result_multiplier(text)
            return value is not None and abs(value - target) < .005

        text = cls._box_text(grabber, reader, region, left_only=True,
                             matches=matches, numeric=parse_result_multiplier)
        return parse_result_multiplier(text)

    def _read_region_text(self, key, grabber, reader):
        region = self.store.get(f"mode_regions.{self.mode}.{key}")
        if not region:
            raise ValueError(f"ناحیهٔ {key} تنظیم نشده")
        image = grabber.grab(region)
        image = cv2.resize(image, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
        return reader.read(image)[0]

    def _read_balance(self, grabber, reader):
        """Wallet balance; the only trustworthy proof that a bet settled."""
        region = self.store.get('wallet_region')
        if not region:
            # The balance only confirms an outcome; the caller decides what to do.
            self._record('wallet_region_missing')
            return None
        image = grabber.grab(region)
        if image is None or not getattr(image, 'size', 0):
            return None
        if self.mode == 'turnbal' and self.store.get('screen_result_auto'):
            # The upper line is the currency name, the lower one is the balance.
            h = image.shape[0]
            line = image[round(h * .47):round(h * .88)]
            text = reader.read_line(cv2.resize(line, None, fx=3, fy=3)).strip().replace(',', '.')
            whole, _, fraction = text.partition('.')
            if whole.isdecimal() and fraction.isdecimal() and len(fraction) >= 6:
                self._balance = float(text)
                return self._balance
        readings = []
        if self.mode == 'classic':
            # Nanogames shows the NND ticker and balance on separate lines.
            # Read only the lower balance line so OCR cannot merge the ticker
            # or Wallet button into the number.
            height = image.shape[0]
            amount_line = image[round(height * .45):round(height * .98), :]
            if amount_line.size:
                line_text = reader.read_line(cv2.resize(
                    amount_line, None, fx=4, fy=4, interpolation=cv2.INTER_CUBIC))
                readings.append(line_text)
                amount = parse_amount(line_text)
                if amount is not None:
                    self._balance = float(amount)
                    self._record('wallet_read', method='nnd_amount_line')
                    return self._balance
        # Match the 2x read used by screen calibration. A 4x-only read often
        # blurs the tiny decimal separator and turns the wallet into a word/number.
        enlarged = cv2.resize(image, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
        text, _ = reader.read(enlarged)
        value = parse_wallet(text)
        readings.append(text)
        if value is None:
            # The wallet badge is a single line; recognition-only can recover
            # punctuation missed by the detector path.
            read_line = getattr(reader, 'read_line', None)
            if callable(read_line):
                line = read_line(cv2.resize(image, None, fx=3, fy=3,
                                            interpolation=cv2.INTER_CUBIC))
                readings.append(line)
                value = parse_wallet(line)
        if value is None:
            self._record('wallet_unreadable', ocr_text=' | '.join(readings))
        else:
            self._balance = value
        return value

    def _balance_before_bet(self, grabber, reader):
        """The wallet as it stood before this bet; the site deducts on placement."""
        return self._balance if self._balance is not None else self._read_balance(grabber, reader)

    @staticmethod
    def _settled_outcome(before, after, stake, target):
        """Win/loss from the wallet delta, or None while the bet is not settled."""
        if before is None or after is None:
            return None
        tolerance = stake * .02 + 1e-9
        delta = after - before
        if abs(delta - stake * (target - 1)) <= tolerance:
            return 'win'
        if abs(delta + stake) <= tolerance:
            return 'loss'
        return None

    @staticmethod
    def _turnbal_settled_outcome(before, after, stake):
        """Trendbal color payouts vary; classify a real wallet gain as a win."""
        if before is None or after is None or stake is None:
            return None
        delta = after - before
        tolerance = float(stake) * .02 + 1e-9
        if delta > tolerance:
            return 'win'
        if abs(delta + float(stake)) <= tolerance:
            return 'loss'
        return None

    def _amount_field_text(self, grabber, reader, region=None, expected=None) -> str:
        """The stake input as OCR sees it (enlarged like the cash-out field)."""
        return self._box_text(
            grabber, reader,
            region or self.store.get(f'mode_regions.{self.mode}.amount_region'),
            matches=(None if expected is None else lambda text: amount_matches(text, expected)),
            numeric=parse_amount)

    def _read_amount(self, grabber, reader, region=None):
        """Strict read of the field: one number only (used for the base stake)."""
        if self.mode == 'turnbal' and self.store.get('screen_result_auto') and region:
            image = grabber.grab(region)
            if image is not None and image.size:
                pad = image.shape[0] // 6
                line = cv2.resize(image[pad:-pad], None, fx=3, fy=3)
                text = reader.read_line(line)
                amount = parse_amount(text)
                if amount is not None and ('.' in text or ',' in text):
                    return amount
        return parse_amount(self._amount_field_text(grabber, reader, region))

    def _amount_is_set(self, grabber, reader, amount, region=None) -> bool:
        return amount_matches(self._amount_field_text(grabber, reader, region, amount), amount)

    def _confirm_classic_amount(self, grabber, reader, amount):
        if self.mode != 'classic':
            return
        anchor = self._field_anchor(grabber, reader, 'amount')
        if anchor:
            point, region = anchor
        else:
            region = self.store.get('mode_regions.classic.amount_region')
            if not region:
                return
            point = (region['x'] + region['width'] // 3,
                     region['y'] + region['height'] // 2)
        for _ in range(2):
            if self._stop:
                return
            text = self._amount_field_text(grabber, reader, region, amount)
            if amount_matches(text, amount):
                return
            time.sleep(.12)
        # Same fallback as during staging: noisy OCR around the 1/2 and x2
        # buttons must not block a correct stake; the copied field text is exact.
        x, y = to_absolute(point, grabber.monitors(), int(region.get('monitor', 1)))
        copied = self._clipboard_amount(x, y)
        if copied is not None and copied == Decimal(str(amount)):
            return
        if copied is not None:
            text = format(copied, 'f')
        self._record('stake_mismatch', expected=str(amount), readback=text[:60])
        raise StakeMismatch(f'مبلغ {amount} پیش از کلیک تأیید نشد. مقدار خوانده‌شده {text[:30]}')

    def _start_stakes(self, grabber, reader):
        anchor = self._field_anchor(grabber, reader, 'amount')
        region = (anchor[1] if anchor else
                  self.store.get(f'mode_regions.{self.mode}.amount_region'))
        if not region:
            raise ValueError(
                'ناحیهٔ فیلد مبلغ شرط تنظیم نشده؛ «فیلد مبلغ شرط» را از '
                'کالیبراسیون انتخاب کنید')
        base = self.store.get(f'base_stakes.{self.mode}')
        if isinstance(base, str) and not base.strip():
            base = None
        if base is None:
            # The tiny stake field reads badly now and then: only two
            # identical reads count as the site's stake.
            for _attempt in range(4):
                first = self._read_amount(grabber, reader, region)
                if first is not None and first == self._read_amount(grabber, reader, region):
                    base = first
                    break
                time.sleep(.2)
            if base is None:
                raise ValueError(
                    'مبلغ پایه از ورودی سایت تأیید نشد؛ مبلغ پایه را در تنظیمات وارد کنید')
            self.store.set(f'base_stakes.{self.mode}', str(base))
            self.store.save()
        stakes = StakeProgression(
            base,
            max_doublings=None,
            mode=self.mode,
            risk_level=self.store.get('risk_level', 'HIGH'),
            cashout_targets=(self.store.get('classic_cashout_stages')
                             if self.mode == 'classic' else None),
            recovery_stakes=(self.store.get('classic_recovery_stakes')
                             if self.mode == 'classic' else None),
        )
        self._record('base_stake', amount=str(stakes.base),
                     recoveries=self.store.get('classic_recovery_stakes') if self.mode == 'classic' else None)
        return stakes

    def _set_amount(self, amount, grabber, reader):
        if self._stop or not self.store.get('live_bets', True):
            return False
        if self.mode == 'turnbal' and self.store.get('screen_result_auto'):
            region = self.store.get('mode_regions.turnbal.amount_region')
            current = self._read_amount(grabber, reader, region) if region else None
            if current is not None:
                # The calibrated field includes the leading digits. Cropping
                # off the currency icon can also remove the first digit.
                if current != amount:
                    point = (region['x'] + region['width'] // 3, region['y'] + region['height'] // 2)
                    if self._stop or not focus_game_window():
                        return False
                    set_numeric_value(*to_absolute(point, grabber.monitors(), region.get('monitor', 1)), amount)
                    time.sleep(.1)
                if self._read_amount(grabber, reader, region) == amount:
                    self._verified_amount = amount
                    self._record('stake_setting', amount=str(amount), verified=True, source='calibration')
                    return True
        anchor = self._field_anchor(grabber, reader, 'amount')
        if anchor:
            point, region = anchor
        else:
            region = self.store.get(f'mode_regions.{self.mode}.amount_region')
            if not region:
                return False
            point = (region['x'] + region['width'] // 3,
                     region['y'] + region['height'] // 2)
        if self._verified_amount in (None, amount) and self._amount_is_set(grabber, reader, amount, region):
            self._verified_amount = amount
            return True
        if self._stop:
            return False
        # The tiny stake field is read back badly now and then; a doubled stake
        # must not be abandoned (or bet unverified) because of one miss, so the
        # typing/read-back cycle is repeated before the value is rejected.
        verified = False
        readback = ''
        source = 'ocr'
        expected_amount = Decimal(str(amount))
        for attempt in range(3):
            if self._stop:
                return False
            if attempt and anchor:
                located = self._field_anchor(grabber, reader, 'amount')
                if located is None:
                    break
                point, region = located
            x, y = to_absolute(point, grabber.monitors(), int(region.get('monitor', 1)))
            set_numeric_value(x, y, amount)
            time.sleep(.15)
            for _read in range(4):
                readback = self._amount_field_text(grabber, reader, region, amount)
                if amount_matches(readback, amount):
                    verified = True
                    break
                time.sleep(.15)
            if verified:
                break
            # OCR of the stake row can pick up the nearby 1/2 and x2 quick
            # buttons ("5.00000000 /2 D X"); the browser's copied field text
            # contains the exact value.
            copied = self._clipboard_amount(x, y)
            if copied is not None:
                readback = format(copied, 'f')
                if copied == expected_amount:
                    verified = True
                    source = 'clipboard'
                    break
            displayed = copied if copied is not None else parse_amount(readback)
            if displayed is not None and displayed > expected_amount:
                self._verified_amount = None
                self._record('stake_mismatch', expected=str(amount), readback=readback[:60])
                raise StakeMismatch(f'مبلغ سایت از {amount} بیشتر است. مقدار خوانده‌شده {readback[:30]}')
            # The page may still be committing the previous value: give it a
            # moment before the field is selected and typed into again.
            time.sleep(.4)
        self._record('stake_setting', amount=str(amount), verified=verified,
                     readback=readback.strip()[:60], source=source)
        self._verified_amount = amount if verified else None
        return verified

    def _stage_entry(self, decision, amount, grabber, reader) -> None:
        """Cash-out and stake work, done before the click needs to happen.

        It runs while the prediction is still being computed (or right after
        the previous outcome), so the click itself is only a mouse click.
        """
        # Both modes set the site's auto cash out the same way before betting.
        if self._cashout_for != decision.target and self._enabled('cashout'):
            if not self._set_cashout(decision.target, grabber, reader):
                raise ValueError('ثبت ضریب Auto cash out تأیید نشد')
            self._cashout_for = decision.target
        if not self._set_amount(amount, grabber, reader):
            raise ValueError('ثبت مبلغ شرط تأیید نشد')

    # ── حلقهٔ اصلی ────────────────────────────────────────────────────────
    def run(self) -> None:
        self._exit_reason = 'user_stop'
        try:
            self._run_batch()
        except Exception as exc:
            self._exit_reason = f'error: {exc}'
            self.message.emit(f"فیکس صفحه ناموفق بود. {exc}" if self.fix_only
                              else f"اجرا متوقف شد: {exc}")
            # The message alone cannot say where a bare error came from.
            self._record("error", error=str(exc),
                         trace=traceback.format_exc()[-700:])
        finally:
            # Every ending is written down, so a stop never looks like silence.
            self._exit_reason = self._exit_reason or 'unknown'
            self._record('engine_exit', reason=self._exit_reason)

    def _fix_screen(self, grabber, reader):
        self.message.emit('در حال فیکس صفحهٔ باز Edge')
        window = capture_game_window()
        if not window:
            raise ValueError('پنجرهٔ Nanogames در Edge پیدا نشد')
        monitors = grabber.monitors()
        x = window['x'] + window['width'] // 2
        y = window['y'] + window['height'] // 2
        monitor = next((i for i, bounds in enumerate(monitors[1:], 1)
                        if bounds['left'] <= x < bounds['left'] + bounds['width']
                        and bounds['top'] <= y < bounds['top'] + bounds['height']), 1)
        window['monitor'] = monitor
        local = monitor_local(window, monitors)
        # A round can be in flight (Cash Out shown instead of Bet) or OCR can
        # misread one tiny card for a moment; keep retrying until the betting
        # phase is visible instead of failing the whole start after one second.
        deadline = time.monotonic() + 90.0
        while True:
            if self._stop:
                return False
            try:
                fields, values = detect_layout(
                    grabber.grab(local), local, reader, self.mode,
                    self._enabled('cashout'),
                    fallback_bet_points=(self.store.get('bet_points')
                                         if self.mode == 'turnbal' else None),
                    fallback_bet_point_monitor=self.store.get('bet_point_monitor'),
                    fallback_reference_region=(self.store.get('history_region')
                                               if self.mode == 'turnbal' else None))
            except ValueError as exc:
                if time.monotonic() >= deadline:
                    self._record('screen_fix_failed', error=str(exc))
                    raise
                if isinstance(exc, HistoryNotVisible) and focus_game_window():
                    scroll_up(x, y)
                time.sleep(.7)
                continue
            if self._stop:
                return False
            if capture_game_window() != {key: value for key, value in window.items() if key != 'monitor'}:
                raise ValueError('پنجره هنگام فیکس صفحه جابه‌جا شد')
            self.store.save_calibration(dict(fields, edge_window=window, screen_result_auto=True))
            self._record('screen_fixed', samples=values, regions=fields)
            self.history_seen.emit([(value, classify(value, *self._thresholds())) for value in values])
            self.screen_fixed.emit(f'صفحه فیکس شد · {len(values)} نمونهٔ تاریخچه خوانده شد')
            return True
        return False

    def _run_batch(self):
        if not self.auto_fix:
            self._place_game_window()
        auto_cashout = self._enabled('cashout')
        self.message.emit('آماده‌سازی پنجرهٔ Nanogames در Edge')
        if not focus_game_window():
            self._exit_reason = 'game_window_not_foreground'
            self.message.emit('پنجرهٔ Nanogames در پیش‌زمینه نیست؛ اجرا متوقف شد')
            self._record('game_window_not_foreground')
            return
        observe_count = max(1, int(self.store.get('observe_count', 10) or 10))
        play_count = max(1, int(self.store.get('play_count', 6) or 6))
        grabber, reader, batch = Grabber(), Reader(), Batch(observe_count, play_count)
        if self.auto_fix and not self._fix_screen(grabber, reader):
            return
        if self.fix_only:
            self._exit_reason = 'screen_fixed'
            return
        classic_button = self.mode == "classic" and bool(self.store.get("edge_window"))
        track_rounds = self.mode == 'turnbal' and bool(self.store.get('history_scan_region'))
        round_row = pending_row = end_time = None
        live_samples = []
        settled_balance = None
        stakes = self._start_stakes(grabber, reader)
        cumulative_profit = Decimal('0')
        active = False
        active_color = None
        entered_at = charts_at = active_notice_at = 0.0
        candidate = None
        stable = 0
        last_progress = -1
        history_since = time.monotonic()
        entry_staged = False
        entry_prepared = False
        baseline = None
        settle_candidate = None
        settle_stable = 0
        confirmed = None
        active_target = None
        cycle = 1
        staging_failures = 0
        open_reads = 0
        wallet_wait_since = None
        wallet_wait_attempts = 0
        self.message.emit(f"چرخه ۱ — جمع‌آوری {observe_count} نتیجه؛ پایه {stakes.base}")
        while not self._stop:
            now = time.monotonic()
            if track_rounds and batch.plan and end_time is None:
                # A persistent BANG belongs to the previous round. Only a
                # stable one-card shift opens another entry window.
                row = self._read_charts(grabber, reader)
                if self.store.get('history_newest_first', False):
                    row.reverse()
                signature = tuple(v for v, _ in row)
                if signature and signature != round_row and signature == pending_row:
                    steps = card_shift(round_row or (), signature) if round_row else 0
                    if steps:
                        end_time = time.monotonic()
                        live_samples.extend(row[-steps:])
                        live_samples = live_samples[-observe_count:]
                        self.round_result.emit(*row[-1])
                        self._record('turnbal_round_end', cycle=cycle, color=row[-1][1],
                                     new_cards=steps)
                        if steps > 1:
                            # The chart was unreadable for a while and several
                            # rounds finished meanwhile; resync instead of
                            # stopping the session.
                            self._record('history_resync', cycle=cycle, new_cards=steps)
                            self._say(f'{steps} نتیجهٔ تازه یک‌جا خوانده شد؛ ادامه می‌دهیم')
                    elif active:
                        # The stable row has no usable overlap with the old
                        # row (fast rounds or an OCR miss). Do not park the
                        # session: resync to the newest card and let the
                        # wallet delta prove the outcome of this bet.
                        end_time = time.monotonic()
                        live_samples.append(row[-1])
                        live_samples = live_samples[-observe_count:]
                        self.round_result.emit(*row[-1])
                        self._record('turnbal_round_end', cycle=cycle,
                                     color=row[-1][1], new_cards=0)
                        self._record('history_resync_unknown', cycle=cycle)
                        self._say('نتیجه‌های تازه خوانده شد؛ ادامه می‌دهیم')
                    round_row = signature
                pending_row = signature
                if end_time is None:
                    if active and now - entered_at > TRENBAL_RESULT_TIMEOUT:
                        self._exit_reason = 'round_read_timeout'
                        self._say('نتیجهٔ جدید در تاریخچه پیدا نشد؛ اجرا متوقف شد')
                        return
                    time.sleep(.1)
                    continue
            if active:
                confirmed = None
                balance = self._read_balance(grabber, reader)
                if balance is not None and baseline is None:
                    # The header was unreadable before the entry; adopt the first
                    # usable read rather than dropping the placed bet.
                    baseline = balance
                    self._record('baseline_late', balance=balance)
                stake_now = float(stakes.amount)
                settle_ready = False
                if track_rounds and balance is None:
                    settle_candidate, settle_stable = None, 0
                if baseline is not None and balance is not None:
                    if (settle_candidate is not None
                            and abs(balance - settle_candidate) <= BALANCE_EPS):
                        settle_stable += 1
                    else:
                        settle_candidate, settle_stable = balance, 1
                    settle_ready = settle_stable >= 2
                round_over = False
                if settle_ready:
                    # The end screen is needed for a loss (the stake leaves the
                    # wallet at the start of the round); a cash-out credit, on the
                    # other hand, is final the moment the wallet shows it, so a
                    # round that flies for minutes does not park the session.
                    value, state, _ = self._chart_result(grabber, reader)
                    round_over = (now - end_time >= 1.2) if track_rounds else state == 'bang'
                    if self.store.get('screen_result_auto'):
                        self.reading.emit(float(value or 0), state or 'searching')
                    if self.mode == 'turnbal':
                        outcome = self._turnbal_settled_outcome(
                            baseline, balance, stake_now)
                    else:
                        outcome = self._settled_outcome(
                            baseline, balance, stake_now, active_target)
                    if outcome == 'win' or round_over:
                        confirmed = outcome
                if track_rounds and confirmed is None:
                    if now - end_time < 5:
                        time.sleep(.1)
                        continue
                    self._record('round_unknown', cycle=cycle, baseline=baseline, balance=balance,
                                 stake=str(stakes.amount), color=active_color)
                    self._exit_reason = 'round_outcome_unknown'
                    self._say('موجودی با مبلغ شرط تطابق ندارد؛ برای جلوگیری از کلیک تکراری متوقف شد')
                    return
                if (confirmed is None and round_over and baseline is not None
                        and abs(balance - baseline) > BALANCE_EPS):
                    if self.mode == 'turnbal':
                        # A color payout cannot be inferred from the multiplier
                        # target. If the wallet delta is ambiguous, don't replay
                        # the same decision with a stale stake.
                        self._record('round_unknown', cycle=cycle,
                                     delta=round(balance - baseline, 8),
                                     next_stake=str(stakes.amount))
                        self._say('نتیجهٔ این شرط نامشخص است؛ برای جلوگیری از کلیک اضافه متوقف شد')
                        self._exit_reason = 'round_outcome_unknown'
                        return
                    # The wallet changed but did not prove a win or loss.
                    # Never repeat the final doubled stake after that round.
                    if stakes.at_limit:
                        stakes.reset()
                        self._say(f'نتیجهٔ این دست خوانده نشد؛ بازگشت به مبلغ پایه {stakes.amount}')
                    else:
                        self._say('نتیجهٔ این دست خوانده نشد؛ با همین مبلغ ادامه می‌دهم')
                    self._record('round_unknown', cycle=cycle,
                                 delta=round(balance - baseline, 8), next_stake=str(stakes.amount))
                    baseline = balance
                    active = False
                    entry_staged = False
                    entry_prepared = False
                    self._pending_entry = None
                    open_reads = 0
                    continue
                if (self.mode == 'classic' and active and confirmed is None
                        and now - entered_at > CLASSIC_RESULT_TIMEOUT):
                    self._record('round_read_timeout', cycle=cycle,
                                 elapsed=round(now - entered_at, 1),
                                 wallet_readable=balance is not None, color=active_color)
                    self._say(
                        'نتیجهٔ شرط پس از ۳ دقیقه تأیید نشد؛ '
                        'برای جلوگیری از شرط اضافه اجرا متوقف شد')
                    self._exit_reason = 'round_read_timeout'
                    return
                if (active and now - entered_at > STUCK_AFTER
                        and baseline is not None and balance is not None
                        and abs(balance - baseline) <= BALANCE_EPS):
                    # Long rounds and reconnecting pages are legitimate waits; a
                    # bet that is no longer on the site is not. The wait is long
                    # enough that a bet queued for the next round has already
                    # been deducted, so this cannot cancel it by mistake.
                    button_state = self._bet_state(grabber, reader, active_color)
                    if button_state == 'open':
                        open_reads += 1
                        if open_reads >= 2:
                            self._record('bet_missing', cycle=cycle,
                                         elapsed=round(now - entered_at, 1))
                            self._say('شرط روی سایت نیست؛ دوباره کلیک می‌شود')
                            active = False
                            entry_staged = False
                            entry_prepared = False
                            self._pending_entry = None
                            open_reads = 0
                            continue
                    else:
                        open_reads = 0
                if (self.mode == "turnbal" and active
                        and now - entered_at > TRENBAL_RESULT_TIMEOUT):
                    self._record('round_read_timeout', cycle=cycle,
                                 elapsed=round(now - entered_at, 1), color=active_color)
                    self._say('نتیجهٔ دور خوانده نشد؛ برای جلوگیری از شرط اضافه اجرا متوقف شد')
                    self._exit_reason = 'round_read_timeout'
                    return
                if now - active_notice_at >= 10:
                    # A silent wait looks like a dead bot; say the round is
                    # still running so the run is not stopped by hand.
                    active_notice_at = now
                    self._say(f'در انتظار پایان دور شرط — {int(now - entered_at)} ثانیه')

            if not batch.plan and now - charts_at >= .35:
                charts_at = now
                pairs = self._read_charts(grabber, reader)
                if self.store.get('history_newest_first', False):
                    pairs.reverse()
                if pairs and pairs == candidate:
                    stable += 1
                else:
                    candidate, stable = pairs, 1
                if pairs and stable >= 2:
                    prior = batch.previous
                    fresh = batch.observe(pairs, resync_on_gap=bool(self.store.get('history_scan_region')))
                    if fresh:
                        self.history_seen.emit(list(batch.samples if not batch.plan else pairs))
                        for value, color in fresh:
                            self.round_result.emit(value, color)
                    batch.prepare(self.mode, self._enabled, stakes.cashout_target)
                    if track_rounds and batch.plan:
                        round_row = tuple(v for v, _ in pairs)
                        pending_row = None
                        end_time = time.monotonic() if prior and len(fresh) == 1 else None
                    if self.color_forecaster and batch.plan and len(batch.samples) >= observe_count:
                        colors = [color for _, color in batch.samples]
                        if self.color_forecaster.request(colors):
                            self.message.emit('تحلیل شش رنگ آینده با Ollama…')
                        prediction = self.color_forecaster.result(colors)
                        if prediction and self._shown_color_forecast != (tuple(colors), tuple(prediction)):
                            self._shown_color_forecast = (tuple(colors), tuple(prediction))
                            self.message.emit('پیشنهاد رنگ Ollama: ' + ' · '.join(COLOR_FA[c] for c in prediction))
                        failure = self.color_forecaster.failure(colors)
                        if failure and self._shown_color_forecast != (tuple(colors), 'failed'):
                            self._shown_color_forecast = (tuple(colors), 'failed')
                            self.message.emit(f'پیش‌بینی رنگ ناموفق بود: {failure}')
                    if (self.forecaster.enabled and batch.next
                            and self.forecaster.request([value for value, _ in batch.samples])):
                        self._forecast_measured = False
                        self.message.emit('پیش‌بینی ۵ ضریب بعدی با Ollama…')
                    if not batch.plan and len(batch.samples) != last_progress:
                        history_since = time.monotonic()
                        last_progress = len(batch.samples)
                        self.message.emit(f'چرخه {cycle} — مشاهده {last_progress} از {observe_count}')

            if active and confirmed is not None:
                bet_stake = stakes.amount
                next_amount = stakes.settle(confirmed)
                if confirmed == 'win' and batch.play_count > play_count:
                    # A win settles the extended losing ladder: go back to the
                    # normal routine now, with the configured observation and
                    # round counts, instead of using up the extension.
                    batch.play_count = play_count
                    batch.completed = play_count
                else:
                    batch.completed += 1
                active = False
                entry_prepared = False
                self._pending_entry = None
                self._record('outcome_confirmed', cycle=cycle, number=batch.completed,
                             outcome=confirmed,
                             next_stake=str(next_amount), losses=stakes.losses,
                             next_cashout=stakes.cashout_target if auto_cashout else None)
                # پیگیری سود/زیان تجمعی برای حدضرر و حد سود.
                if track_rounds:
                    cumulative_profit += Decimal(str(balance)) - Decimal(str(baseline))
                    settled_balance = balance
                elif confirmed == 'win':
                    cumulative_profit += bet_stake * (Decimal(str(active_target or 0)) - Decimal(1))
                else:
                    cumulative_profit -= bet_stake
                self.message.emit(
                    f"{'برد' if confirmed == 'win' else 'باخت'} تأیید شد؛ آماده‌سازی مبلغ {next_amount}")
                confirmed = None
                stop_loss = float(self.store.get('stop_loss', 0) or 0)
                take_profit = float(self.store.get('take_profit', 0) or 0)
                if stop_loss > 0 and cumulative_profit <= Decimal(str(-stop_loss)):
                    self._exit_reason = 'stop_loss'
                    self._record('stop_loss', cumulative=str(cumulative_profit))
                    self.message.emit(f'حدضرر رسید (سود/زیان: {cumulative_profit}); اجرا متوقف شد')
                    return
                if take_profit > 0 and cumulative_profit >= Decimal(str(take_profit)):
                    self._exit_reason = 'take_profit'
                    self._record('take_profit', cumulative=str(cumulative_profit))
                    self.message.emit(f'حد سود رسید (سود/زیان: {cumulative_profit}); اجرا متوقف شد')
                    return
                entry_staged = False
                if batch.done:
                    remaining = stakes.remaining_rounds
                    if remaining:
                        # A losing ladder must always walk all six rungs, even
                        # when that pushes the cycle past its configured round
                        # count. The plan is extended, not restarted.
                        template = batch.plan[-1] if batch.plan else Decision(
                            'ادامهٔ پله', 'green', stakes.cashout_target)
                        batch.play_count = batch.completed + remaining
                        batch.plan = batch.plan + (template,) * remaining
                        self._record('ladder_extended', cycle=cycle,
                                     losses=stakes.losses, extra=remaining,
                                     rounds=batch.play_count)
                        self._say(f'ادامهٔ پله تا تسویه؛ {remaining} دست دیگر')
                        continue
                    self._record('batch_finished', cycle=cycle, rounds_observed=play_count)
                    if track_rounds:
                        # Keep a rolling observation window during play.
                        batch.samples = (batch.samples + live_samples)[-observe_count:]
                        live_samples.clear()
                        batch.completed = 0
                        batch.plan = ()
                        batch.prepare(self.mode, self._enabled, stakes.cashout_target)
                        self.color_forecaster.request([color for _, color in batch.samples])
                        self.history_seen.emit(list(batch.samples))
                        cycle += 1
                        continue
                    batch.restart()
                    candidate, stable = None, 0
                    self._chart_image = None
                    cycle += 1
                    last_progress = -1
                    history_since = time.monotonic()
                    self.message.emit(f'چرخه {cycle} — جمع‌آوری {observe_count} نتیجهٔ تازه')
                    continue

            if active:
                time.sleep(.1)
                continue

            # Trendbal uses the Ollama color forecast to set the remaining
            # entries in this batch; Classic never creates a ColorForecaster.
            if self.mode == 'turnbal' and self.color_forecaster and batch.plan:
                forecast_colors = [color for _, color in batch.samples]
                raw_colors = self.color_forecaster.result(forecast_colors)
                if raw_colors:
                    safe_colors = reduce_yellow_risk(raw_colors)
                    fallback = next((c for c in safe_colors if c in ('red', 'green')), 'green')
                    safe_colors = (safe_colors + [fallback] * batch.play_count)[:batch.play_count]
                    target = batch.plan[0].target
                    prefix = batch.plan[:batch.completed]
                    remaining = tuple(Decision('پیشنهاد Ollama', color, target)
                                      for color in safe_colors[batch.completed:])
                    batch.plan = prefix + remaining

            decision = batch.next
            if decision:
                if self.mode == 'turnbal':
                    previous_amount = stakes.amount
                    next_amount = stakes.prepare_color(decision.color)
                    if next_amount != previous_amount:
                        self._record('yellow_base_stake', previous_stake=str(previous_amount),
                                     next_stake=str(next_amount), losses=stakes.losses)
                        self._say('شرط زرد با مبلغ پایه ثبت می‌شود')
                if auto_cashout:
                    decision = replace(decision, target=stakes.cashout_target)
                if not entry_staged:
                    # Slow input/OCR work happens while the prediction is still
                    # being computed, never between its arrival and the click.
                    try:
                        if (classic_button or track_rounds) and not focus_game_window():
                            raise ValueError('پنجرهٔ Nanogames برای ثبت مبلغ و کش‌اوت در پیش‌زمینه نیست')
                        self._stage_entry(decision, stakes.amount, grabber, reader)
                    except StakeMismatch:
                        raise
                    except (ValueError, OSError) as exc:
                        staging_failures += 1
                        self._record('staging_failed', attempt=staging_failures,
                                     amount=str(stakes.amount), error=str(exc))
                        if staging_failures >= STAGING_ATTEMPTS:
                            self._exit_reason = f'staging_failed: {exc}'
                            raise
                        self._say(f'{exc}؛ تلاش دوباره {staging_failures + 1} از {STAGING_ATTEMPTS}')
                        time.sleep(.6)
                        continue
                    staging_failures = 0
                    entry_staged = True
                values = [value for value, _ in batch.samples]
                forecast = None if track_rounds else self.forecaster.result(values)
                failure = self.forecaster.failure(values)
                if failure and not self._forecast_warned:
                    self._forecast_warned = True
                    self._record('forecast_failed', error=failure)
                    self.message.emit('پیش‌بینی Ollama ناموفق بود؛ کلیک پس از تشخیص پایان دور')
                if not track_rounds and not forecast and not failure and self.forecaster.enabled:
                    # The end-of-round screen cannot change the entry any more;
                    # skipping its OCR keeps the click at the answer's arrival.
                    self._waiting('waiting_forecast', '۱۰ نتیجه آماده؛ منتظر پیش‌بینی Ollama',
                                  samples=len(batch.samples))
                    time.sleep(.05)
                    continue
                if forecast:
                    # Answer arrived: place the bet for the next round now instead
                    # of waiting for the slow end-of-round screen.
                    ready_at = self.forecaster.ready_at(values)
                    self.message.emit('پیش‌بینی: ' + ' · '.join(f'{value:.2f}×' for value in forecast))
                    self.decision.emit(decision.title, decision.color, decision.target)
                    # Read before the click: the stake leaves the wallet with the bet.
                    baseline = self._balance_before_bet(grabber, reader)
                    self._confirm_classic_amount(grabber, reader, stakes.amount)
                    if not self._click(decision.color, grabber):
                        if classic_button and not self._stop:
                            time.sleep(.25)
                            continue
                        if self._stop:
                            break
                        self._exit_reason = 'click_refused'
                        return
                    active = True
                    active_color = decision.color
                    active_target = decision.target
                    settle_candidate, settle_stable, confirmed = None, 0, None
                    entered_at = active_notice_at = time.monotonic()
                    open_reads = 0
                    # A prediction places several bets; only the first click waits
                    # for it, so later rounds leave the delay empty.
                    if not self._forecast_measured and ready_at is not None:
                        waited = round(entered_at - ready_at, 2)
                    else:
                        waited = None
                    self._forecast_measured = True
                    self._record('entry_click', cycle=cycle, number=batch.completed + 1,
                                 color=decision.color, target=decision.target,
                                 stake=str(stakes.amount), source='forecast',
                                 predictions=forecast,
                                 click_after_prediction=waited,
                                 baseline=baseline)
                    self.message.emit(
                        f'چرخه {cycle} — کلیک پیش‌بینی برای دست {batch.completed + 1} از {play_count}؛ مبلغ {stakes.amount}')
                    continue

            if track_rounds and decision:
                if end_time is None:
                    continue
                first = self._read_balance(grabber, reader)
                baseline = self._read_balance(grabber, reader)
                label = self._button_text(grabber, reader, decision.color)
                _, phase, _ = self._chart_result(grabber, reader)
                if phase == 'run' or time.monotonic() - end_time > 6:
                    self._record('entry_window_missed', cycle=cycle, phase=phase)
                    end_time = None
                    entry_staged = False
                    continue
                if (first is None or baseline is None or abs(first - baseline) > BALANCE_EPS
                        or 'bet' not in label or color_button_name(label) != decision.color
                        or any(word in label for word in (*BET_QUEUED_WORDS, 'next'))
                        or not focus_game_window()):
                    time.sleep(.1)
                    continue
                field = self.store.get('mode_regions.turnbal.amount_region')
                if field and self._read_amount(grabber, reader, field) != stakes.amount:
                    entry_staged = False
                    time.sleep(.1)
                    continue
                if time.monotonic() - end_time > 6:
                    end_time = None
                    entry_staged = False
                    continue
                if settled_balance is not None and abs(baseline - settled_balance) > BALANCE_EPS:
                    self._exit_reason = 'balance_changed_before_click'
                    self._say('موجودی پس از ثبت نتیجه تغییر کرد؛ کلیک بعدی انجام نشد')
                    return
                self._pending_entry = decision
                entry_prepared = True
                end_time = None
                pending_row = None
            button_open = classic_button and decision and self._classic_button_region(grabber)
            state, value, text = None, None, ''
            if not button_open and not (track_rounds and entry_prepared):
                value, state, text = self._chart_result(grabber, reader)
                if state:
                    self.reading.emit(float(value or 0), state)
                elif self.store.get('screen_result_auto'):
                    self.reading.emit(0, 'searching')
            if not batch.next:
                elapsed = int(time.monotonic() - history_since)
                state = 'unreadable' if not candidate else 'checking' if stable < 2 else 'waiting'
                label = {'unreadable': 'تاریخچه خوانده نشد؛ صفحه را بررسی کنید',
                         'checking': 'تأیید تاریخچه', 'waiting': 'منتظر نتیجهٔ جدید'}[state]
                self._waiting('collecting_history',
                              f'{len(batch.samples)} از {observe_count} — {label} — {elapsed} ثانیه',
                              samples=len(batch.samples), history_state=state, elapsed=elapsed,
                              latest=candidate[-1][0] if candidate else None)
            elif classic_button and not button_open:
                self._waiting("waiting_bet_button", "منتظر نمایش دکمهٔ فعال Bet")
            elif not classic_button and state != 'bang' and not (track_rounds and entry_prepared):
                pending = self.forecaster.enabled and not self.forecaster.result(
                    [value for value, _ in batch.samples])
                reason = 'waiting_forecast' if pending else 'waiting_end'
                note = ('۱۰ نتیجه آماده؛ منتظر پیش‌بینی Ollama' if pending
                        else '۱۰ نتیجه آماده؛ منتظر تشخیص پایان دور')
                self._waiting(reason, note, state=state, result_text=text)
            entry_open = button_open if classic_button else state == 'bang' and value is not None
            if not entry_open:
                wallet_wait_since = None
                wallet_wait_attempts = 0
            if decision and entry_open and not entry_prepared:
                self._pending_entry = decision
                baseline = self._balance_before_bet(grabber, reader)
                if baseline is None:
                    if classic_button:
                        self._pending_entry = None
                        now = time.monotonic()
                        if wallet_wait_since is None:
                            wallet_wait_since = now
                        wallet_wait_attempts += 1
                        elapsed = now - wallet_wait_since
                        if elapsed >= PREBET_WALLET_TIMEOUT:
                            self._exit_reason = 'wallet_unreadable'
                            self._record('wallet_read_timeout',
                                         attempts=wallet_wait_attempts,
                                         elapsed=round(elapsed, 1))
                            self._say(
                                'موجودی کیف پول خوانده نشد؛ برای جلوگیری از کلیک اشتباه اجرا متوقف شد. '
                                'فیکس صفحه خودکار را بزنید و دوباره شروع کنید')
                            return
                        remaining = max(0, int(PREBET_WALLET_TIMEOUT - elapsed))
                        self._waiting(
                            "balance_unavailable",
                            f"موجودی کیف پول خوانده نشد؛ تلاش مجدد تا {remaining} ثانیه")
                        time.sleep(.25)
                        continue
                    wallet_wait_since = None
                    wallet_wait_attempts = 0
                    # The balance confirms the outcome only; one bad read must
                    # not drop an entry that was already decided.
                    self._record('balance_unavailable')
                    self.message.emit('موجودی کیف پول خوانده نشد؛ نتیجه با اولین خواندن معتبر تأیید می‌شود')
                else:
                    wallet_wait_since = None
                    wallet_wait_attempts = 0
                entry_prepared = True
                if not classic_button:
                    continue

            if entry_prepared and self._pending_entry is not None:
                decision = self._pending_entry
                self.decision.emit(decision.title, decision.color, decision.target)
                self._confirm_classic_amount(grabber, reader, stakes.amount)
                if not self._click(decision.color, grabber):
                    if classic_button and not self._stop:
                        time.sleep(.25)
                        continue
                    if self._stop:
                        break
                    self._exit_reason = 'click_refused'
                    return
                self._pending_entry = None
                active = True
                active_color = decision.color
                active_target = decision.target
                settle_candidate, settle_stable, confirmed = None, 0, None
                entered_at = active_notice_at = time.monotonic()
                open_reads = 0
                self._record('entry_click', cycle=cycle, number=batch.completed + 1,
                             color=decision.color, target=decision.target, stake=str(stakes.amount),
                             baseline=baseline)
                self.message.emit(f'چرخه {cycle} — کلیک دست {batch.completed + 1} از {play_count}؛ مبلغ {stakes.amount}')
            time.sleep(max(.05, float(self.store.get('interval_ms', 250)) / 1000))
        self._exit_reason = 'user_stop'
        self._say('اجرا با STOP متوقف شد')
