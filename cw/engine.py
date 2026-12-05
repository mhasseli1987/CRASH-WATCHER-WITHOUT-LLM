"""موتور پایش: خواندن ضریب، تشخیص BANG / YOU WON و اجرای قانون‌ها."""
from __future__ import annotations

import time
from pathlib import Path

import cv2
import numpy as np
from PySide6.QtCore import QThread, Signal

from .capture import Grabber
from .clicker import click_point
from .ocr import Reader, parse_multiplier, text_state
from .rules import classify, evaluate
from .settings import ROOT

CAL_DIR = ROOT / "calibration"
THUMB = (64, 32)
MATCH_MIN = 0.82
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

    def __init__(self, store, mode: str, parent=None):
        super().__init__(parent)
        self.store = store
        self.mode = mode
        self._stop = False
        self._templates = {}
        self._templates_at = 0.0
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
            score = _score(current, template)
            if score >= best:
                best_key, best = key, score
        return STATE_OF.get(best_key) if best_key else None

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

    def _click(self, color: str) -> None:
        if not bool(self.store.get("live_bets", True)):
            return
        points = self.store.get("bet_points", {}) or {}
        point = points.get(color)
        if not point:
            return
        try:
            click_point(
                int(point[0]),
                int(point[1]),
                bool(self.store.get("click_restore_cursor", True)),
            )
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

        while not self._stop:
            try:
                img = grabber.grab(self.store.get("result_region"))
            except Exception as exc:
                self.message.emit(f"خطای تصویر: {exc}")
                time.sleep(0.5)
                continue

            text, _scores = reader.read(img)
            value = parse_multiplier(text)
            found = self._match_state(img) or text_state(text)
            if found is None:
                found = "run" if value is not None else state
            state = found

            if found == "run" and value is not None:
                last_value = value
                ended = False
                if last_emit != ("run", round(value, 2)):
                    last_emit = ("run", round(value, 2))
                    self.reading.emit(value, "run")
            elif found == "bang" and not ended:
                ended = True
                crash = last_value if last_value is not None else value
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
            elif found == "won":
                if last_emit is None or last_emit[0] != "won":
                    last_emit = ("won", 0)
                    self.reading.emit(float(last_value or 0.0), "won")

            if pending is not None and time.monotonic() >= pending[0]:
                self._click(pending[1])
                pending = None

            interval = max(0.05, float(self.store.get("interval_ms", 250)) / 1000.0)
            time.sleep(interval)

        self.message.emit("پایش متوقف شد")
