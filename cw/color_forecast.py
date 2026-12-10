"""Ollama forecasts for Trend Ball's red/green/yellow result chart."""
from __future__ import annotations

import json
import threading
import urllib.request
from collections import Counter

from .forecast import DEFAULT_MODEL, DEFAULT_URL

COLORS = ("red", "green", "yellow")
COLOR_FA = {"red": "قرمز", "green": "سبز", "yellow": "زرد"}


def reduce_yellow_risk(predictions):
    """Keep yellow only when Ollama repeatedly expects it; favor red/green otherwise."""
    predictions = list(predictions or ())
    if not predictions or any(color not in COLORS for color in predictions):
        return predictions
    non_yellow = [color for color in predictions if color != "yellow"]
    fallback = Counter(non_yellow).most_common(1)[0][0] if non_yellow else "green"
    yellow_supported = predictions[:3].count("yellow") >= 2
    result = [color if color != "yellow" or yellow_supported else fallback
              for color in predictions]
    # Even with a strong yellow signal, cap exposure to one yellow in six rounds.
    yellow_seen = False
    for index, color in enumerate(result):
        if color == "yellow":
            if yellow_seen:
                result[index] = fallback
            else:
                yellow_seen = True
    return result


def parse_color_predictions(text, horizon=6):
    if not text:
        return None
    try:
        payload = json.loads(str(text).strip())
    except Exception:
        return None
    values = payload.get("predictions") if isinstance(payload, dict) else payload
    if not isinstance(values, (list, tuple)) or len(values) < horizon:
        return None
    result = [str(value).strip().lower() for value in values[:horizon]]
    return result if all(value in COLORS for value in result) else None


def ask_ollama_colors(store, colors, horizon=6):
    node = store.get("color_forecast") or {}
    model = str(node.get("model") or DEFAULT_MODEL)
    url = str(node.get("url") or DEFAULT_URL)
    timeout = float(node.get("timeout", 30) or 30)
    history = ", ".join(colors)
    body = json.dumps({
        "model": model,
        "prompt": (
            "Crash game result color history, oldest to newest: " + history + ".\n"
            f"Estimate the next {horizon} result colors. Return JSON only in this exact form: "
            '{"predictions":["red","green","yellow"]}. '
            "Each item must be exactly red, green, or yellow. No multipliers, numbers, or prose."
        ),
        "stream": False,
        "format": "json",
        "think": False,
        "options": {"temperature": 0.4, "num_predict": 160},
    }).encode("utf-8")
    request = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        answer = json.loads(response.read().decode("utf-8"))
    return str(answer.get("response", ""))


class ColorForecaster:
    def __init__(self, store):
        self.store = store
        self._lock = threading.Lock()
        self._pending = None
        self._ready = {}
        self._failed = {}
        self._thread = None

    @property
    def enabled(self):
        return bool(self.store.get("color_forecast.enabled", False))

    @staticmethod
    def signature(colors):
        return tuple(colors)

    def request(self, colors):
        signature = self.signature(colors)
        if not self.enabled or not signature or any(c not in COLORS for c in signature):
            return False
        with self._lock:
            if signature in self._ready or signature in self._failed or self._pending == signature:
                return False
            if self._thread is not None and self._thread.is_alive():
                return False
            horizon = int(self.store.get("color_forecast.horizon", 6) or 6)
            self._pending = signature
            self._thread = threading.Thread(target=self._run, args=(signature, horizon), daemon=True)
            self._thread.start()
            return True

    def _run(self, signature, horizon):
        try:
            answer = ask_ollama_colors(self.store, list(signature), horizon)
            predictions = parse_color_predictions(answer, horizon)
            if predictions is None:
                raise ValueError("پاسخ Ollama باید شامل شش رنگ معتبر باشد")
            with self._lock:
                self._ready[signature] = predictions
        except Exception as exc:
            with self._lock:
                self._failed[signature] = str(exc) or exc.__class__.__name__
        finally:
            with self._lock:
                self._pending = None

    def result(self, colors):
        with self._lock:
            return self._ready.get(self.signature(colors))

    def failure(self, colors):
        with self._lock:
            return self._failed.get(self.signature(colors))
