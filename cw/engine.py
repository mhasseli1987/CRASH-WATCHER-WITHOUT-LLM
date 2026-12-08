"""موتور پایش: خواندن ضریب، تشخیص BANG / YOU WON و اجرای قانون‌ها."""
from __future__ import annotations

import time
import json
import traceback
from decimal import Decimal
from pathlib import Path

import cv2
import numpy as np
from PySide6.QtCore import QThread, Signal

from .batch import Batch
from .capture import Grabber, to_absolute
from .charts import sync_history
from .clicker import click_point, focus_game_window, set_numeric_value
from .window import capture_game_window, place_game_window
from .forecast import Forecaster

from .ocr import (Reader, amount_matches, parse_result_multiplier, parse_multipliers,
                  text_state, parse_amount, parse_wallet)
from .stakes import StakeProgression
from .rules import classify, evaluate
from .settings import ROOT

CAL_DIR = ROOT / "calibration"
CAL_META = CAL_DIR / "meta.json"
# Layout the shipped bang/normal/won frames were captured with (403x220 box).
LEGACY_RESULT_REGION = {"x": 274, "y": 363, "width": 403, "height": 220}
THUMB = (64, 32)
MATCH_MIN = 0.82
BET_BUTTON_MIN = 0.58
BET_BUTTON_MARGIN = 0.06
# How many times one entry may be re-staged before the session gives up on it.
STAGING_ATTEMPTS = 6
# A wallet delta smaller than this is noise, not money that moved. OCR drops
# the last digit of the balance now and then; that jitter must not stop a bet
# from ever looking settled.
BALANCE_EPS = 1e-5
# Seconds with an unmoved wallet before the bet button decides if a bet exists.
STUCK_AFTER = 45.0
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


def _thumb(img: np.ndarray) -> np.ndarray:
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    return cv2.resize(gray, THUMB, interpolation=cv2.INTER_AREA).astype("float32")


def _score(a: np.ndarray, b: np.ndarray) -> float:
    a = (a - a.mean()) / (a.std() + 1e-6)
    b = (b - b.mean()) / (b.std() + 1e-6)
    return float((a * b).mean())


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

    def __init__(self, store, mode: str, parent=None):
        super().__init__(parent)
        self.store = store
        self.mode = mode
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
        self._forecast_warned = False
        self._forecast_measured = False  # the click delay was already logged for this prediction
        self._cashout_for = None   # cash-out target already written to the site
        self._balance = None       # last readable wallet balance
        self._exit_reason = None   # why the loop ended; recorded when it does

    def stop(self) -> None:
        self._stop = True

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
        region = self.store.get("history_region")
        if region and int(region.get("width") or 0) > 0:
            try:
                image = grabber.grab(region)
                if self._chart_image is not None and np.array_equal(image, self._chart_image):
                    values = list(self._chart_values)
                else:
                    # The history numbers are small; enlarging the crop improves OCR.
                    enlarged = cv2.resize(image, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
                    text, _scores = reader.read(enlarged)
                    values = parse_multipliers(text, limit)
                    if values:
                        self._chart_image = image.copy()
                        self._chart_values = list(values)
            except Exception:
                values = []
        if not values:
            return []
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

    def _button_region(self):
        return self.store.get(f"mode_regions.{self.mode}.bet_button_region") or self.store.get("bet_button_region")

    def _button_text(self, grabber, reader) -> str:
        """What the bet button says right now (its own label is the proof)."""
        region = self._button_region()
        if not region:
            return ''
        image = grabber.grab(region)
        if image is None or not getattr(image, 'size', 0):
            return ''
        enlarged = cv2.resize(image, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
        return reader.read(enlarged)[0].lower()

    def _bet_state(self, grabber, reader):
        """queued (a bet is in), open (the button would place one), or None.

        This is how a click that the site never took is told apart from a bet
        that is still waiting for its round: the button shows a cancel action
        only while a bet is queued.
        """
        text = self._button_text(grabber, reader)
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
        point = (self.store.get("classic_bet_point") if self.mode == "classic"
                 else (self.store.get("bet_points", {}) or {}).get(color))
        if not point:
            self.message.emit("محل دکمه تنظیم نشده")
            return False
        try:
            x, y = to_absolute(point, grabber.monitors(), int(self.store.get("bet_point_monitor", 1)))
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
    def _box_text(grabber, reader, region, left_only=False) -> str:
        """OCR of one monitor-relative region, enlarged like the site fields."""
        if not region:
            return ''
        image = grabber.grab(region)
        if image is None or not getattr(image, 'size', 0):
            return ''
        if left_only:
            width = int(image.shape[1] * .45) or image.shape[1]
            image = image[:, :width]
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
        frame = grab(box)
        if not isinstance(frame, np.ndarray) or not frame.size:
            return None
        height, width = frame.shape[:2]
        top = int(height * FIELD_LABEL_TOP)
        band = frame[top:, :int(width * FIELD_LABEL_WIDTH)]
        if not band.size:
            return None
        # The labels are big enough at 1:1; enlarging this band only costs time.
        scale = 1
        words = ('amount',) if key == 'amount' else ('auto', 'cash')
        for text, (bx, by, _bw, bh) in boxes_of(band):
            clean = ' '.join(str(text).lower().split())
            if not all(word in clean for word in words):
                continue
            left = bx / scale
            bottom = top + (by + bh) / scale
            point = (int(box['x'] + left + 40),
                     int(box['y'] + bottom + FIELD_LABEL_GAP))
            region = {'monitor': box['monitor'],
                      'x': int(box['x'] + left - 10),
                      'y': int(box['y'] + bottom + FIELD_LABEL_GAP - 12),
                      'width': FIELD_READBACK[0], 'height': FIELD_READBACK[1]}
            return point, region
        return None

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
                return False
            point = (region['x'] + region['width'] // 3,
                     region['y'] + region['height'] // 2)
        return self._type_cashout(target, grabber, reader, point, region)

    def _type_cashout(self, target, grabber, reader, point, region):
        """Type the target and read it back; one unreadable pass is retried."""
        x, y = to_absolute(point, grabber.monitors(), int(region.get('monitor', 1)))
        verified = False
        for _attempt in range(2):
            if self._stop:
                return False
            set_numeric_value(x, y, target)
            for _read in range(3):
                value = self._read_cashout(grabber, reader, region)
                if value is not None and abs(value - target) < .011:
                    verified = True
                    break
                time.sleep(.15)
            if verified:
                break
        self._record('auto_cashout_setting', target=target, readback=None, verified=verified)
        return verified

    @classmethod
    def _read_cashout(cls, grabber, reader, region):
        """Read the Auto cash out field back from the page.

        OCR misses the small value when the whole wide field is cropped; the
        value sits at its left edge, so only that part is enlarged.
        """
        text = cls._box_text(grabber, reader, region, left_only=True)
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
        enlarged = cv2.resize(image, None, fx=4, fy=4, interpolation=cv2.INTER_CUBIC)
        text, _ = reader.read(enlarged)
        value = parse_wallet(text)
        if value is None:
            self._record('wallet_unreadable', ocr_text=text)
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

    def _amount_field_text(self, grabber, reader, region=None) -> str:
        """The stake input as OCR sees it (enlarged like the cash-out field)."""
        return self._box_text(
            grabber, reader,
            region or self.store.get(f'mode_regions.{self.mode}.amount_region'))

    def _read_amount(self, grabber, reader, region=None):
        """Strict read of the field: one number only (used for the base stake)."""
        return parse_amount(self._amount_field_text(grabber, reader, region))

    def _amount_is_set(self, grabber, reader, amount, region=None) -> bool:
        return amount_matches(self._amount_field_text(grabber, reader, region), amount)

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
        stakes = StakeProgression(base)
        self._record('base_stake', amount=str(stakes.base))
        return stakes

    def _set_amount(self, amount, grabber, reader):
        if self._stop or not self.store.get('live_bets', True):
            return False
        anchor = self._field_anchor(grabber, reader, 'amount')
        if anchor:
            point, region = anchor
        else:
            region = self.store.get(f'mode_regions.{self.mode}.amount_region')
            if not region:
                return False
            point = (region['x'] + region['width'] // 3,
                     region['y'] + region['height'] // 2)
        if self._amount_is_set(grabber, reader, amount, region):
            return True
        if self._stop:
            return False
        x, y = to_absolute(point, grabber.monitors(), int(region.get('monitor', 1)))
        # The tiny stake field is read back badly now and then; a doubled stake
        # must not be abandoned (or bet unverified) because of one miss, so the
        # typing/read-back cycle is repeated before the value is rejected.
        verified = False
        readback = ''
        for attempt in range(3):
            if self._stop:
                return False
            set_numeric_value(x, y, amount)
            for _read in range(4):
                readback = self._amount_field_text(grabber, reader, region)
                if amount_matches(readback, amount):
                    verified = True
                    break
                time.sleep(.15)
            if verified:
                break
            # The page may still be committing the previous value: give it a
            # moment before the field is selected and typed into again.
            time.sleep(.4)
        self._record('stake_setting', amount=str(amount), verified=verified,
                     readback=readback.strip()[:60])
        return verified

    def _stage_entry(self, decision, amount, grabber, reader) -> None:
        """Cash-out and stake work, done before the click needs to happen.

        It runs while the prediction is still being computed (or right after
        the previous outcome), so the click itself is only a mouse click.
        """
        # Both modes set the site's auto cash out the same way before betting.
        if self._cashout_for != decision.target and self._enabled('cashout'):
            region = (self.store.get(f'mode_regions.{self.mode}.auto_cashout_region')
                      or (self.store.get('classic_auto_cashout_region')
                          if self.mode == 'classic' else None))
            if region is None and self._field_anchor(grabber, reader, 'cashout') is None:
                # Typing a target into an uncalibrated rectangle is how a stake
                # would land in the wrong field; skip the step and say so.
                self._record('cashout_region_missing')
                self.message.emit('ناحیهٔ Auto cash out برای این حالت تنظیم نشده؛ بدون کش‌اوت ادامه می‌دهم')
            elif not self._set_cashout(decision.target, grabber, reader):
                raise ValueError('ثبت ضریب Auto cash out تأیید نشد')
            else:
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
            self.message.emit(f"اجرا متوقف شد: {exc}")
            # The message alone cannot say where a bare error came from.
            self._record("error", error=str(exc),
                         trace=traceback.format_exc()[-700:])
        finally:
            # Every ending is written down, so a stop never looks like silence.
            self._exit_reason = self._exit_reason or 'unknown'
            self._record('engine_exit', reason=self._exit_reason)

    def _run_batch(self):
        self._place_game_window()
        self.message.emit('آماده‌سازی پنجرهٔ Nanogames در Edge')
        if not focus_game_window():
            self._exit_reason = 'game_window_not_foreground'
            self.message.emit('پنجرهٔ Nanogames در پیش‌زمینه نیست؛ اجرا متوقف شد')
            self._record('game_window_not_foreground')
            return
        observe_count = max(1, int(self.store.get('observe_count', 10) or 10))
        play_count = max(1, int(self.store.get('play_count', 6) or 6))
        grabber, reader, batch = Grabber(), Reader(), Batch(observe_count, play_count)
        stakes = self._start_stakes(grabber, reader)
        cumulative_profit = Decimal('0')
        active = False
        entered_at = charts_at = active_notice_at = 0.0
        candidate = None
        stable = 0
        last_progress = -1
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
        self.message.emit(f"چرخه ۱ — جمع‌آوری {observe_count} نتیجه؛ پایه {stakes.base}")
        while not self._stop:
            now = time.monotonic()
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
                    result_img = self._result_image(grabber)
                    if result_img is None or not getattr(result_img, 'size', 0):
                        result_img = np.zeros((1, 1, 3), 'uint8')
                    result_text, _ = reader.read(result_img, single_line=True)
                    round_over = text_state(result_text) == 'bang'
                    outcome = self._settled_outcome(
                        baseline, balance, stake_now, active_target)
                    if outcome == 'win' or round_over:
                        confirmed = outcome
                if (confirmed is None and round_over and baseline is not None
                        and abs(balance - baseline) > BALANCE_EPS):
                    # A delta that is neither the stake nor the payout is a
                    # misread; keep the stake and carry on with the run.
                    self._record('round_unknown', cycle=cycle,
                                 delta=round(balance - baseline, 8))
                    self._say('نتیجهٔ این دست خوانده نشد؛ با همین مبلغ ادامه می‌دهم')
                    baseline = balance
                    active = False
                    entry_staged = False
                    entry_prepared = False
                    self._pending_entry = None
                    open_reads = 0
                    continue
                if (active and now - entered_at > STUCK_AFTER
                        and baseline is not None and balance is not None
                        and abs(balance - baseline) <= BALANCE_EPS):
                    # Long rounds and reconnecting pages are legitimate waits; a
                    # bet that is no longer on the site is not. The wait is long
                    # enough that a bet queued for the next round has already
                    # been deducted, so this cannot cancel it by mistake.
                    if self._bet_state(grabber, reader) == 'open':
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
                    fresh = batch.observe(pairs)
                    if fresh:
                        self.history_seen.emit(list(batch.samples if not batch.plan else pairs))
                        for value, color in fresh:
                            self.round_result.emit(value, color)
                    batch.prepare(self.mode, self._enabled, float(self.store.get('cashout_target', 1.9)))
                    if (self.forecaster.enabled and batch.next
                            and self.forecaster.request([value for value, _ in batch.samples])):
                        self._forecast_measured = False
                        self.message.emit('پیش‌بینی ۵ ضریب بعدی با Ollama…')
                    if not batch.plan and len(batch.samples) != last_progress:
                        last_progress = len(batch.samples)
                        self.message.emit(f'چرخه {cycle} — مشاهده {last_progress} از {observe_count}')

            if active and confirmed is not None:
                bet_stake = stakes.amount
                next_amount = stakes.settle(confirmed)
                batch.completed += 1
                active = False
                entry_prepared = False
                self._pending_entry = None
                self._record('outcome_confirmed', cycle=cycle, number=batch.completed,
                             outcome=confirmed,
                             next_stake=str(next_amount), losses=stakes.losses)
                # پیگیری سود/زیان تجمعی برای حدضرر و حد سود.
                if confirmed == 'win':
                    cumulative_profit += bet_stake * (Decimal(str(active_target or 0)) - Decimal(1))
                else:
                    cumulative_profit -= bet_stake
                # Set/read back the next amount before any further entry. A
                # stake that could not be read back must not end the session:
                # the entry stage below retypes it before its click.
                staged = self._set_amount(next_amount, grabber, reader)
                if staged:
                    self.message.emit(
                        f"{'برد' if confirmed == 'win' else 'باخت'} تأیید شد؛ مبلغ بعدی {next_amount}")
                else:
                    self._record('stake_unconfirmed', amount=str(next_amount))
                    self.message.emit(
                        f'مبلغ بعدی {next_amount} تأیید نشد؛ قبل از کلیک دوباره ثبت می‌شود')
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
                # Only a stake that was written and read back leaves the next
                # entry's inputs ready; otherwise the stage below rewrites it.
                entry_staged = staged
                if batch.done:
                    self._record('batch_finished', cycle=cycle, rounds_observed=play_count)
                    batch.restart()
                    candidate, stable = None, 0
                    self._chart_image = None
                    cycle += 1
                    entry_staged = False
                    self._cashout_for = None
                    last_progress = -1
                    self.message.emit(f'چرخه {cycle} — جمع‌آوری {observe_count} نتیجهٔ تازه')
                    continue

            if active:
                time.sleep(.1)
                continue

            if not active and batch.next:
                if not entry_staged:
                    # Slow input/OCR work happens while the prediction is still
                    # being computed, never between its arrival and the click.
                    try:
                        self._stage_entry(batch.next, stakes.amount, grabber, reader)
                    except ValueError as exc:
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
                forecast = self.forecaster.result(values)
                failure = self.forecaster.failure(values)
                if failure and not self._forecast_warned:
                    self._forecast_warned = True
                    self._record('forecast_failed', error=failure)
                    self.message.emit('پیش‌بینی Ollama ناموفق بود؛ کلیک پس از تشخیص پایان دور')
                if not forecast and not failure and self.forecaster.enabled:
                    # The end-of-round screen cannot change the entry any more;
                    # skipping its OCR keeps the click at the answer's arrival.
                    self._waiting('waiting_forecast', '۱۰ نتیجه آماده؛ منتظر پیش‌بینی Ollama',
                                  samples=len(batch.samples))
                    time.sleep(.05)
                    continue
                if forecast:
                    # Answer arrived: place the bet for the next round now instead
                    # of waiting for the slow end-of-round screen. Colour and
                    # target stay those of this cycle's rule; the prediction only
                    # decides the moment.
                    decision = batch.next
                    ready_at = self.forecaster.ready_at(values)
                    self.message.emit('پیش‌بینی: ' + ' · '.join(f'{value:.2f}×' for value in forecast))
                    self.decision.emit(decision.title, decision.color, decision.target)
                    # Read before the click: the stake leaves the wallet with the bet.
                    baseline = self._balance_before_bet(grabber, reader)
                    if not self._click(decision.color, grabber):
                        self._exit_reason = 'click_refused'
                        break
                    active = True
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

            img = self._result_image(grabber)
            text, _ = reader.read(img, single_line=True)
            value = parse_result_multiplier(text)
            state = text_state(text)
            if state is None and isinstance(img, np.ndarray) and img.size:
                state = self._match_state(img)
            if state is None and value is not None:
                state = 'run'
            if state:
                self.reading.emit(float(value or 0), state)
            if not batch.next:
                self._waiting('collecting_history', f'جمع‌آوری تاریخچه: {len(batch.samples)} از {observe_count}',
                              samples=len(batch.samples))
            elif state != 'bang':
                pending = self.forecaster.enabled and not self.forecaster.result(
                    [value for value, _ in batch.samples])
                reason = 'waiting_forecast' if pending else 'waiting_end'
                note = ('۱۰ نتیجه آماده؛ منتظر پیش‌بینی Ollama' if pending
                        else '۱۰ نتیجه آماده؛ منتظر تشخیص پایان دور')
                self._waiting(reason, note, state=state, result_text=text)
            if batch.next and state == 'bang' and value is not None and not entry_prepared:
                decision = batch.next
                # Latch the decided entry: the end screen can pass while the
                # cash-out, stake and counter work below runs.
                self._pending_entry = decision
                try:
                    self._stage_entry(decision, stakes.amount, grabber, reader)
                except ValueError as exc:
                    self._pending_entry = None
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
                baseline = self._balance_before_bet(grabber, reader)
                if baseline is None:
                    # The balance confirms the outcome only; one bad read must
                    # not drop an entry that was already decided.
                    self._record('balance_unavailable')
                    self.message.emit('موجودی کیف پول خوانده نشد؛ نتیجه با اولین خواندن معتبر تأیید می‌شود')
                entry_prepared = True
                continue  # Recheck the end screen after input/OCR work.

            if entry_prepared and self._pending_entry is not None:
                decision = self._pending_entry
                self.decision.emit(decision.title, decision.color, decision.target)
                if not self._click(decision.color, grabber):
                    self._exit_reason = 'click_refused'
                    break
                self._pending_entry = None
                active = True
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
