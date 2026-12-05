"""موتور پایش: خواندن ضریب، تشخیص BANG / YOU WON و اجرای قانون‌ها."""
from __future__ import annotations

import time
from pathlib import Path

import cv2
import numpy as np
from PySide6.QtCore import QThread, Signal

from .capture import Grabber, to_absolute
from .charts import colors_in_cells, sync_history
from .clicker import click_point
from .ocr import Reader, parse_multiplier, parse_multipliers, text_state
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
                text, _scores = reader.read(grabber.grab(region))
            except Exception:
                text = ""
            values = parse_multipliers(text, limit)
        if not values:
            return []
        colors = []
        region = self.store.get("colors_region")
        if region and int(region.get("width") or 0) > 0:
            try:
                colors = colors_in_cells(grabber.grab(region), len(values))
            except Exception:
                colors = []
        red_thr, yellow_thr = self._thresholds()
        pairs = []
        for index, value in enumerate(values):
            color = colors[index] if index < len(colors) else None
            pairs.append((value, color or classify(value, red_thr, yellow_thr)))
        return pairs

    # ── کمک‌ها ────────────────────────────────────────────────────────────
    def _enabled(self, key: str) -> bool:
        return self.store.enabled(self.mode, key)

    def _thresholds(self):
        red = float(self.store.get("thresholds.red", 2.0))
        yellow = float(self.store.get("thresholds.yellow", 10.0))
        return red, yellow

    def _decide(self, seq, round_no: int):
        target = float(self.store.get("cashout_target", 1.90))
        decision = evaluate(self.mode, seq, self._enabled, target)
        if decision is None:
            return None
        gap = int(self.store.get("min_gap", 2))
        if round_no - self._last_bet_round < gap:
            self.message.emit(f"فاصلهٔ قانون ({gap} دور) — رد شد")
            return None
        colors = [color for _, color in seq]
        streak = 0
        for color in reversed(colors):
            if color != decision.color:
                break
            streak += 1
        if streak >= int(self.store.get("max_streak", 3)):
            self.message.emit("سقف استریک — رد شد")
            return None
        self._last_bet_round = round_no
        return decision

    def _click(self, color: str, grabber) -> None:
        if not bool(self.store.get("live_bets", True)):
            return
        points = self.store.get("bet_points", {}) or {}
        point = points.get(color)
        if not point:
            self.message.emit(f"مختصات کلیکِ رنگ {color} تنظیم نشده")
            return
        try:
            x, y = to_absolute(
                point,
                grabber.monitors(),
                int(self.store.get("bet_point_monitor", 0) or 0),
            )
            click_point(
                x,
                y,
                bool(self.store.get("click_restore_cursor", True)),
            )
            self.message.emit(f"کلیک {color} در ({x}, {y}) ارسال شد")
        except Exception as exc:  # pragma: no cover
            self.message.emit(f"کلیک ناموفق: {exc}")

    # ── حلقهٔ اصلی ────────────────────────────────────────────────────────
    def run(self) -> None:
        grabber = Grabber()
        try:
            reader = Reader()
        except Exception as exc:
            self.message.emit(f"OCR بالا نیامد: {exc}")
            return

        seq = []
        ended = False
        last_value = None
        state = "run"
        pending = None
        last_emit = None
        button_was_running = False
        # ترتیب سایت: چپ قدیمی‌تر، راست جدیدتر (ضریب تازه به راست اضافه می‌شود).
        newest_first = bool(self.store.get("history_newest_first", False))
        try:
            seeded = self._read_charts(grabber, reader)
        except Exception as exc:
            self.message.emit(f"خواندن تاریخچه ناموفق: {exc}")
            seeded = []
        if seeded:
            sync_history(seq, seeded, None, newest_first)
            self.history_seen.emit(list(seq[-6:]))
        charts_at = time.monotonic()

        while not self._stop:
            button_state = None
            button_region = self.store.get("bet_button_region")
            if button_region and int(button_region.get("width") or 0) > 0:
                try:
                    button_state = self._match_bet_button(grabber.grab(button_region))
                except Exception as exc:
                    self.message.emit(f"خواندن دکمهٔ Bet ناموفق: {exc}")
            try:
                img = grabber.grab(self.store.get("result_region"))
            except Exception as exc:
                self.message.emit(f"خطای تصویر: {exc}")
                time.sleep(0.5)
                continue

            try:
                text, _scores = reader.read(img)
            except Exception as exc:
                self.message.emit(f"OCR ناموفق: {exc}")
                time.sleep(0.1)
                continue
            value = parse_multiplier(text)
            if button_state == "running":
                found = "run"
                button_was_running = True
            elif button_state == "ready":
                found = "bang" if button_was_running else "ready"
                button_was_running = False
            else:
                found = self._match_state(img) or text_state(text)
            if found is None:
                found = "run" if value is not None else state
            state = found

            if pending is not None and found == "run":
                pending = None

            if value is None and found == "run":
                time.sleep(max(0.05, float(self.store.get("interval_ms", 250)) / 1000.0))
                continue

            if found == "run" and value is not None:
                last_value = value
                ended = False
                if last_emit != ("run", round(value, 2)):
                    last_emit = ("run", round(value, 2))
                    self.reading.emit(value, "run")
            elif found == "bang" and not ended:
                ended = True
                crash = value if value is not None else last_value
                if crash is not None:
                    crash = float(crash)
                    red_thr, yellow_thr = self._thresholds()
                    color = classify(crash, red_thr, yellow_thr)
                    seq.append((crash, color))
                    del seq[:-30]
                    self.round_result.emit(crash, color)
                    decision = self._decide(seq, len(seq))
                    if decision is not None:
                        self.decision.emit(decision.title, decision.color, decision.target)
                        pending = (time.monotonic() + 0.45, decision.color)
                    else:
                        pending = None
            elif found == "won":
                if last_emit is None or last_emit[0] != "won":
                    last_emit = ("won", 0)
                    self.reading.emit(float(last_value or 0.0), "won")

            if time.monotonic() - charts_at >= 0.8:
                charts_at = time.monotonic()
                tail = seq[-1] if seq else None
                try:
                    charts = self._read_charts(grabber, reader)
                except Exception as exc:
                    self.message.emit(f"خواندن تاریخچه ناموفق: {exc}")
                    charts = []
                if sync_history(seq, charts, tail, newest_first):
                    self.history_seen.emit(list(seq[-6:]))

            if pending is not None and time.monotonic() >= pending[0]:
                self._click(pending[1], grabber)
                pending = None

            interval = max(0.05, float(self.store.get("interval_ms", 250)) / 1000.0)
            time.sleep(interval)

        self.message.emit("پایش متوقف شد")
