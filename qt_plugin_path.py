"""تنها جای تنظیم مسیر پلاگین‌های Qt (داخل venv خودکار پیدا نمی‌شود)."""
from __future__ import annotations

import os
from pathlib import Path

import PySide6


def ensure_plugin_path() -> Path:
    plugins = Path(PySide6.__file__).resolve().parent / "plugins"
    if plugins.is_dir():
        # مقدار قبلی (اگر از جای دیگری آمده باشد) نباید مانع شود؛ Qt با مسیر
        # غلط خطای «no Qt platform plugin could be initialized» می‌دهد.
        os.environ["QT_PLUGIN_PATH"] = str(plugins)
        os.environ["QT_QPA_PLATFORM_PLUGIN_PATH"] = str(plugins / "platforms")
    return plugins
