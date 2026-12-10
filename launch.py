"""اجرای Crash Watcher با ثبت خطاها؛ مخصوص اجرای بی‌کنسول (pythonw)."""
from __future__ import annotations

import sys
import traceback
from pathlib import Path

BASE = Path(__file__).resolve().parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

from qt_plugin_path import ensure_plugin_path  # noqa: E402
from cw.settings import ROOT  # noqa: E402

ensure_plugin_path()


def main() -> int:
    ROOT.mkdir(parents=True, exist_ok=True)
    stream = open(ROOT / "startup.log", "w", encoding="utf-8", buffering=1)
    sys.stdout = stream
    sys.stderr = stream
    try:
        from main import main as run_app
        return run_app()
    except SystemExit:
        raise
    except BaseException:
        traceback.print_exc()
        raise
    finally:
        stream.flush()


if __name__ == "__main__":
    raise SystemExit(main())
