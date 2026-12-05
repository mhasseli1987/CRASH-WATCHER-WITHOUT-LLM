"""اجرای Crash Watcher با ثبت خطاها؛ مخصوص اجرای بی‌کنسول (pythonw)."""
from __future__ import annotations

import runpy
import sys
import traceback
from pathlib import Path

BASE = Path(__file__).resolve().parent
LOG = BASE / "startup.log"
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

from qt_plugin_path import ensure_plugin_path  # noqa: E402

ensure_plugin_path()


def main() -> int:
    stream = open(LOG, "w", encoding="utf-8", buffering=1)
    sys.stdout = stream
    sys.stderr = stream
    try:
        runpy.run_path(str(BASE / "main.py"), run_name="__main__")
    except SystemExit:
        raise
    except BaseException:
        traceback.print_exc()
        raise
    finally:
        stream.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
