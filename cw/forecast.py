"""پیش‌بینی ۵ ضریب بعدی با مدل محلی Ollama، بدون توقف حلقهٔ پایش.

درخواست در یک رشتهٔ پس‌زمینه فرستاده می‌شود تا تشخیص پایان دور و کلیک
هیچ‌وقت پشت شبکه منتظر نماند. هر پنجرهٔ ۱۰ ضریبی یک‌بار پیش‌بینی می‌شود
و آمدن پاسخش فقط زمان کلیک را جلو می‌اندازد؛ رنگ و هدف شرط همیشه از
قانون همان چرخه (Batch.plan) می‌آید، نه از خود پیش‌بینی.
"""
from __future__ import annotations

import json
import re
import threading
import time
import urllib.request

HORIZON = 5
DEFAULT_URL = "http://127.0.0.1:11434/api/generate"
DEFAULT_MODEL = "qwen3:1.7b"
NUMBER = re.compile(r"(\d+(?:[.,]\d+)?)")
KEYS = ("predictions", "prediction", "values", "result", "multipliers")


def _prompt(values, horizon: int) -> str:
    # English keeps the small local model from echoing the input window.
    listed = ", ".join(f"{float(value):.2f}" for value in values)
    slots = ", ".join(["number"] * horizon)
    return (
        "Recent multipliers of a crash game, oldest to newest: " + listed + "\n"
        f"Estimate the next {horizon} multipliers after these. "
        f"Answer with JSON only: {{\"predictions\": [{slots}]}}. "
        "No prose, no reasoning. Every number between 1.00 and 100.00."
    )


def parse_predictions(text, horizon: int = HORIZON):
    """اعداد پیش‌بینی را از پاسخ مدل بیرون می‌کشد؛ پاسخ نامعتبر ← None."""
    if not text:
        return None
    payload = None
    try:
        payload = json.loads(str(text).strip())
    except Exception:
        payload = None
    candidates = None
    if isinstance(payload, dict):
        for key in KEYS:
            if isinstance(payload.get(key), (list, tuple)):
                candidates = list(payload[key])
                break
    elif isinstance(payload, (list, tuple)):
        candidates = list(payload)
    if candidates is None:
        candidates = NUMBER.findall(str(text))
    values = []
    for item in candidates:
        try:
            value = float(str(item).replace(",", "."))
        except (TypeError, ValueError):
            continue
        if 1.0 <= value <= 10000.0:
            values.append(value)
    return values[:horizon] or None


def ask_ollama(store, values, horizon: int = HORIZON) -> str:
    """یک درخواست generate به Ollama محلی؛ متن پاسخ را برمی‌گرداند."""
    node = store.get("forecast") if store is not None else None
    node = node if isinstance(node, dict) else {}
    url = str(node.get("url") or DEFAULT_URL)
    model = str(node.get("model") or DEFAULT_MODEL)
    timeout = float(node.get("timeout", 20) or 20)
    body = json.dumps({
        "model": model,
        "prompt": _prompt(values, horizon),
        "stream": False,
        "format": "json",
        # Thinking models otherwise spend the whole budget on hidden reasoning
        # and return an empty answer; Ollama ignores this on older models.
        "think": False,
        "options": {"temperature": 0.4, "num_predict": 400},
    }).encode("utf-8")
    request = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        answer = json.loads(response.read().decode("utf-8"))
    return str(answer.get("response", ""))


class Forecaster:
    """یک پیش‌بینی در پس‌زمینه برای هر پنجرهٔ ضریب."""

    def __init__(self, store=None):
        self.store = store
        self._lock = threading.Lock()
        self._pending = None
        self._ready = {}
        self._ready_at = {}
        self._failed = {}
        self._thread = None

    def _config(self, key, default=None):
        node = self.store.get("forecast") if self.store is not None else None
        return node.get(key, default) if isinstance(node, dict) else default

    @property
    def enabled(self) -> bool:
        return bool(self._config("enabled", False))

    @staticmethod
    def signature(values):
        return tuple(round(float(value), 2) for value in values)

    def request(self, values) -> bool:
        """درخواست پیش‌بینی تازه؛ فقط وقتی رشتهٔ پس‌زمینه آزاد است."""
        signature = self.signature(values)
        if not signature or not self.enabled:
            return False
        with self._lock:
            if signature in self._ready or signature in self._failed:
                return False
            if self._pending == signature:
                return False
            if self._thread is not None and self._thread.is_alive():
                return False
            horizon = int(self._config("horizon", HORIZON) or HORIZON)
            self._pending = signature
            self._thread = threading.Thread(
                target=self._run, args=(signature, list(values), horizon), daemon=True)
            self._thread.start()
            return True

    def result(self, values):
        return self._ready.get(self.signature(values))

    def ready_at(self, values):
        """Monotonic time the answer for this window became available."""
        return self._ready_at.get(self.signature(values))

    def failure(self, values):
        return self._failed.get(self.signature(values))

    def _run(self, signature, values, horizon):
        try:
            predictions = parse_predictions(ask_ollama(self.store, values, horizon), horizon)
            if predictions is None:
                raise ValueError("پاسخ مدل قابل خواندن نبود")
            tail = [round(float(value), 2) for value in list(values)[-len(predictions):]]
            if sorted(predictions) == sorted(tail):
                # Echoing the window means no prediction at all: fall back.
                raise ValueError("مدل فقط تاریخچه را تکرار کرد")
            with self._lock:
                self._ready[signature] = predictions
                self._ready_at[signature] = time.monotonic()
        except Exception as exc:
            with self._lock:
                self._failed[signature] = str(exc) or exc.__class__.__name__
        finally:
            with self._lock:
                if self._pending == signature:
                    self._pending = None
