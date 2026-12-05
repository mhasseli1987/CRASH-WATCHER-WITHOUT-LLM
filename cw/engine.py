"""موتور پایش: خواندن ضریب، تشخیص BANG / YOU WON و اجرای قانون‌ها."""
from __future__ import annotations

import time
import json
from pathlib import Path

import cv2
import numpy as np
from PySide6.QtCore import QThread, Signal

from .batch import Batch
from .capture import Grabber, to_absolute
from .charts import sync_history
from .clicker import click_point, set_numeric_value
from .ocr import Reader, parse_result_multiplier, parse_multipliers, text_state, parse_amount, parse_bet_counts
from .stakes import StakeProgression
from .rules import classify, evaluate
from .settings import ROOT

CAL_DIR = ROOT / "calibration"
THUMB = (64, 32)
MATCH_MIN = 0.82
BET_BUTTON_MIN = 0.58
BET_BUTTON_MARGIN = 0.06
STATE_OF = {"normal": "run", "bang": "bang", "won": "won"}


def _thumb(img: np.ndarray) -> np.ndarray:
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    return cv2.resize(gray, THUMB, interpolation=cv2.INTER_AREA).astype("float32")


def _score(a: np.ndarray, b: np.ndarray) -> float:
    a = (a - a.mean()) / (a.std() + 1e-6)
    b = (b - b.mean()) / (b.std() + 1e-6)
    return float((a * b).mean())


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

    def stop(self) -> None:
        self._stop = True

    # ── قالب‌های کالیبراسیون ──────────────────────────────────────────────
    def _load_templates(self):
        now = time.monotonic()
        if self._templates and now - self._templates_at < 2.0:
            return self._templates
        self._templates_at = now
        templates = {}
        for key in ("normal", "bang", "won"):
            path = CAL_DIR / f"{key}.png"
            if not path.exists():
                continue
            img = cv2.imread(str(path))
            if img is None:
                continue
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
                # The history numbers are small; enlarging the crop improves OCR.
                image = cv2.resize(image, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
                text, _scores = reader.read(image)
            except Exception:
                text = ""
            values = parse_multipliers(text, limit)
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

    def _button_region(self):
        return self.store.get(f"mode_regions.{self.mode}.bet_button_region") or self.store.get("bet_button_region")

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
            return False

    def _record(self, event, **data):
        record = dict(time=time.time(), mode=self.mode, event=event, **data)
        with (ROOT / "session-events.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")

    def _set_cashout(self, target, grabber, reader):
        region = self.store.get("classic_auto_cashout_region")
        if not region or self._stop or not self.store.get('live_bets', True):
            return False
        point = (region['x'] + region['width'] // 3, region['y'] + region['height'] // 2)
        x, y = to_absolute(point, grabber.monitors(), int(region.get('monitor', 1)))
        set_numeric_value(x, y, target)
        text, _ = reader.read(grabber.grab(region))
        value = parse_result_multiplier(text)
        verified = value is not None and abs(value - target) < .011
        self._record('auto_cashout_setting', target=target, readback=value, verified=verified)
        return verified

    def _read_region_text(self, key, grabber, reader):
        region = self.store.get(f"mode_regions.{self.mode}.{key}")
        if not region:
            raise ValueError(f"ناحیهٔ {key} تنظیم نشده")
        image = grabber.grab(region)
        image = cv2.resize(image, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
        return reader.read(image)[0]

    def _read_counts(self, grabber, reader):
        region = self.store.get(f'mode_regions.{self.mode}.bet_stats_region')
        if not region:
            raise ValueError('ناحیهٔ Live Stats تنظیم نشده')
        image = grabber.grab(region)
        # The grey Win/Lose labels are low contrast on the dark panel.
        bright = np.max(image, axis=2).astype('uint8')
        mask = cv2.threshold(bright, 55, 255, cv2.THRESH_BINARY_INV)[1]
        image = cv2.cvtColor(cv2.resize(mask, None, fx=4, fy=4), cv2.COLOR_GRAY2BGR)
        return parse_bet_counts(reader.read(image)[0])

    def _read_amount(self, grabber, reader):
        return parse_amount(self._read_region_text('amount_region', grabber, reader))

    def _start_stakes(self, grabber, reader):
        base = self.store.get(f'base_stakes.{self.mode}')
        if base is None:
            base = self._read_amount(grabber, reader)
            if base is None or base != self._read_amount(grabber, reader):
                raise ValueError('مبلغ پایه از ورودی سایت تأیید نشد')
            self.store.set(f'base_stakes.{self.mode}', str(base))
            self.store.save()
        stakes = StakeProgression(base)
        self._record('base_stake', amount=str(stakes.base))
        return stakes

    def _set_amount(self, amount, grabber, reader):
        if self._stop or not self.store.get('live_bets', True):
            return False
        region = self.store.get(f'mode_regions.{self.mode}.amount_region')
        if not region:
            return False
        if self._read_amount(grabber, reader) == amount:
            return True
        if self._stop:
            return False
        point = (region['x'] + region['width'] // 3, region['y'] + region['height'] // 2)
        x, y = to_absolute(point, grabber.monitors(), int(region.get('monitor', 1)))
        set_numeric_value(x, y, amount)
        verified = self._read_amount(grabber, reader) == amount
        self._record('stake_setting', amount=str(amount), verified=verified)
        return verified

    # ── حلقهٔ اصلی ────────────────────────────────────────────────────────
    def run(self) -> None:
        try:
            self._run_batch()
        except Exception as exc:
            self.message.emit(f"اجرا متوقف شد: {exc}")
            self._record("error", error=str(exc))

    def _run_batch(self):
        grabber, reader, batch = Grabber(), Reader(), Batch()
        stakes = self._start_stakes(grabber, reader)
        active = False
        entered_at = charts_at = 0.0
        candidate = None
        stable = 0
        latest_fresh = False
        last_progress = -1
        auto_configured = False
        entry_prepared = False
        baseline = None
        pending_result = None
        counter_candidate = None
        counter_stable = 0
        confirmed = None
        cycle = 1
        self.message.emit(f"چرخه ۱ — جمع‌آوری ۱۰ نتیجه؛ پایه {stakes.base}")
        while not self._stop:
            now = time.monotonic()
            if active and now - entered_at > 180:
                self._record('round_timeout', cycle=cycle)
                self.message.emit('نتیجهٔ شرط خود ربات تأیید نشد؛ اجرا متوقف شد')
                return
            if active:
                confirmed = None
                counts = self._read_counts(grabber, reader)
                if counts is not None:
                    delta = (counts[0] - baseline[0], counts[1] - baseline[1])
                    if delta not in ((0, 0), (1, 0), (0, 1)):
                        raise ValueError('شمارندهٔ برد/باخت تغییر مبهم دارد؛ مبلغ تغییر نکرد')
                    if counts == counter_candidate:
                        counter_stable += 1
                    else:
                        counter_candidate, counter_stable = counts, 1
                    if counter_stable >= 2 and delta != (0, 0):
                        outcome = 'win' if delta == (1, 0) else 'loss'
                        confirmed = outcome

            if now - charts_at >= .35:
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
                        if active and (len(fresh) > 1 or pending_result is not None):
                            raise ValueError('پایان دست گم شده یا نتیجهٔ شرط قبلی تأیید نشده است')
                        latest_fresh = True
                        self.history_seen.emit(list(batch.samples if not batch.plan else pairs))
                        for value, color in fresh:
                            self.round_result.emit(value, color)
                        if active:
                            pending_result = fresh[-1]
                    batch.prepare(self.mode, self._enabled, float(self.store.get('cashout_target', 1.9)))
                    if not batch.plan and len(batch.samples) != last_progress:
                        last_progress = len(batch.samples)
                        self.message.emit(f'چرخه {cycle} — مشاهده {last_progress} از ۱۰')

            if active and confirmed is not None and pending_result is not None:
                next_amount = stakes.settle(confirmed)
                batch.completed += 1
                active = False
                entry_prepared = False
                self._record('outcome_confirmed', cycle=cycle, number=batch.completed,
                             outcome=confirmed, result=pending_result[0],
                             next_stake=str(next_amount), losses=stakes.losses)
                # Set/read back the next amount before any further entry.
                if not self._set_amount(next_amount, grabber, reader):
                    self.message.emit('ثبت مبلغ بعدی تأیید نشد؛ اجرا متوقف شد')
                    return
                self.message.emit(f"{'برد' if confirmed == 'win' else 'باخت'} تأیید شد؛ مبلغ بعدی {next_amount}")
                pending_result = confirmed = None
                if batch.done:
                    self._record('batch_finished', cycle=cycle, rounds_observed=5)
                    batch.restart()
                    cycle += 1
                    latest_fresh = False
                    auto_configured = False
                    last_progress = -1
                    self.message.emit(f'چرخه {cycle} — جمع‌آوری ۱۰ نتیجهٔ تازه')
                    continue

            if active:
                time.sleep(.1)
                continue

            img = grabber.grab(self.store.get('result_region'))
            text, _ = reader.read(img)
            value = parse_result_multiplier(text)
            state = text_state(text)
            if state is None and value is not None:
                state = 'run'
            if state:
                self.reading.emit(float(value or 0), state)
            if (batch.next and latest_fresh and state == 'bang'
                    and value is not None and batch.previous
                    and abs(value - batch.previous[-1][0]) < .02):
                decision = batch.next
                if not entry_prepared:
                    if self.mode == 'classic':
                        if not self._enabled('cashout'):
                            raise ValueError('کش‌اوت کلاسیک خاموش است')
                        if not auto_configured:
                            if not self._set_cashout(decision.target, grabber, reader):
                                raise ValueError('ثبت ضریب Auto cash out تأیید نشد')
                            auto_configured = True
                    if not self._set_amount(stakes.amount, grabber, reader):
                        raise ValueError('ثبت مبلغ شرط تأیید نشد')
                    baseline = self._read_counts(grabber, reader)
                    if baseline is None or baseline != self._read_counts(grabber, reader):
                        raise ValueError('شمارندهٔ برد/باخت از Live Stats خوانده نشد')
                    entry_prepared = True
                    continue  # Recheck the end screen after input/OCR work.
                self.decision.emit(decision.title, decision.color, decision.target)
                if not self._click(decision.color, grabber):
                    break
                active = True
                counter_candidate, counter_stable, confirmed = None, 0, None
                pending_result = None
                entered_at = time.monotonic()
                latest_fresh = False
                self._record('entry_click', cycle=cycle, number=batch.completed + 1,
                             color=decision.color, target=decision.target, stake=str(stakes.amount),
                             baseline=list(baseline))
                self.message.emit(f'چرخه {cycle} — کلیک دست {batch.completed + 1} از ۵؛ مبلغ {stakes.amount}')
            time.sleep(max(.05, float(self.store.get('interval_ms', 250)) / 1000))
        self.message.emit('اجرا با STOP متوقف شد')
