"""Crash Watcher — نسخهٔ لوکال، فقط ترن‌بال و کلاسیک."""
from __future__ import annotations

import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

from qt_plugin_path import ensure_plugin_path  # noqa: E402

ensure_plugin_path()

from PySide6.QtGui import QFont  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from cw import theme  # noqa: E402
from cw.ui import MainWindow  # noqa: E402


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("Crash Watcher")
    app.setStyle("Fusion")
    font = QFont("Segoe UI", 10, QFont.DemiBold)
    font.setStyleHint(QFont.SansSerif)
    app.setFont(font)
    app.setStyleSheet(theme.QSS)

    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
