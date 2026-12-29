"""تنظیمات برنامه؛ در settings.json کنار همین فایل ذخیره می‌شود."""
from __future__ import annotations

import json
import os
import sys
import tempfile
from copy import deepcopy
from pathlib import Path

BUNDLE_ROOT = Path(__file__).resolve().parent.parent
ROOT = (Path(os.environ.get("LOCALAPPDATA", Path.home())) / "CrashWatcherWithoutLLM"
        if getattr(sys, "frozen", False) else BUNDLE_ROOT)
PATH = ROOT / "settings.json"

DEFAULTS = {
    # جای پنجرهٔ Edge که کالیبراسیون با آن گرفته شده؛ هر اجرا همان‌جا برمی‌گردد.
    "edge_window": None,
    # اندازه و جای پنجرهٔ خود ربات.
    "window_geometry": None,
    # ناحیهٔ ضریب جاری (مختصات همان مونیتور شمارهٔ monitor)
    "result_region": {"monitor": 1, "x": 274, "y": 363, "width": 403, "height": 220},
    # نقطهٔ کلیک سه رنگ
    "bet_points": {"red": [415, 725], "green": [485, 725], "yellow": [554, 725]},
    "bet_point_monitor": 0,
    # جای دکمه‌های x2 و /2 (مختصات مطلق صفحه، monitor صفر)
    "x2_region": None,
    # ناحیهٔ دکمه‌ای که بین Bet (Next round) و Bet تغییر می‌کند.
    "bet_button_region": None,
    # نشان کیف پول در هدر سایت؛ تغییر موجودی، تأیید قطعی برد/باخت است.
    "wallet_region": None,
    # ناحیهٔ نمودار ۶ ضریب آخر و نمودار رنگ‌ها (ربات همیشه زنده می‌خواندشان)
    "history_region": None,
    "colors_region": None,
    "history_count": 6,
    "history_newest_first": False,
    "observe_count": 10,
    "play_count": 6,
    "stop_loss": 0,
    "take_profit": 0,
    "bot_mode": "turnbal",
    "thresholds": {"red": 2.0, "yellow": 10.0},
    "risk_level": "HIGH",
    # Classic fixed cycle: five stages (base + up to four recoveries) and the
    # absolute stake amounts for each stage. Every hand advances one stage,
    # independent of win or loss, and the cycle restarts after the last stage.
    "classic_cashout_stages": [1.25, 1.30, 1.35, 1.40, 1.45],
    "classic_recovery_stakes": ["6", "8", "10", "12"],
    # پیش‌بینی ۵ ضریب بعدی با Ollama محلی؛ کلیک بدون انتظار برای BANG.
    "forecast": {
        "enabled": False,
        "model": "qwen3:1.7b",
        "url": "http://127.0.0.1:11434/api/generate",
        "horizon": 5,
        "timeout": 20,
    },
    # Forecast only the Trend Ball result colors; Classic keeps its own path.
    "color_forecast": {
        "enabled": True,
        "model": "qwen3:1.7b",
        "url": "http://127.0.0.1:11434/api/generate",
        "horizon": 6,
        "timeout": 30,
    },
    "base_stakes": {},  # Captured once per mode, preserved between cycles/starts.
    "mode_regions": {},
    "min_gap": 2,
    "max_streak": 3,
    "interval_ms": 250,
    "live_bets": True,
    "click_restore_cursor": True,
    "rules": {
        "turnbal": {
            "red": True,
            "green": True,
            "yellow": True,
            "pair_flip": True,
            "cashout": False,
        },
        "classic": {
            "pair_flip": True,
            "row_signal": True,
            "streak_signal": True,
            "value_bet": True,
            "cashout": True,
        },
    },
}


def _merge(base: dict, incoming: dict) -> dict:
    """پیش‌فرض‌ها را با مقادیر ذخیره‌شده ترکیب می‌کند."""
    for key, value in (incoming or {}).items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _merge(base[key], value)
        else:
            base[key] = value
    return base


class Store:
    def __init__(self, path: Path = PATH):
        self.path = Path(path)
        self.data = deepcopy(DEFAULTS)
        self.load()

    def load(self) -> None:
        try:
            source = self.path
            if source == PATH and not source.exists():
                source = BUNDLE_ROOT / "settings.example.json"
            incoming = json.loads(source.read_text(encoding="utf-8"))
        except Exception:
            incoming = None
        if isinstance(incoming, dict):
            self.data = _merge(deepcopy(DEFAULTS), incoming)

    def save(self) -> None:
        try:
            self.path.write_text(
                json.dumps(self.data, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception:
            pass

    def save_calibration(self, regions: dict) -> None:
        """Publish the new screen calibration together, after a successful scan."""
        previous = self.data
        self.data = deepcopy(previous)
        name = None
        try:
            for key, value in regions.items():
                self.set(key, value)
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent,
                                             delete=False) as stream:
                name = stream.name
                json.dump(self.data, stream, ensure_ascii=False, indent=2)
            os.replace(name, self.path)
        except Exception:
            self.data = previous
            raise
        finally:
            if name is not None:
                Path(name).unlink(missing_ok=True)

    def get(self, dotted: str, default=None):
        node = self.data
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def set(self, dotted: str, value) -> None:
        parts = dotted.split(".")
        node = self.data
        for part in parts[:-1]:
            child = node.get(part)
            if not isinstance(child, dict):
                child = {}
                node[part] = child
            node = child
        node[parts[-1]] = value

    def enabled(self, mode: str, key: str) -> bool:
        return bool(self.get(f"rules.{mode}.{key}", False))

    def set_enabled(self, mode: str, key: str, on: bool) -> None:
        self.set(f"rules.{mode}.{key}", bool(on))
