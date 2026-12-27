import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from qt_plugin_path import ensure_plugin_path

ensure_plugin_path()
from PySide6.QtWidgets import QApplication
from cw.settings import Store
from cw.ui import MainWindow


class RestartTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["test", "-platform", "offscreen"])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = Store(Path(tmp.name) / "settings.json")
        with patch("cw.ui.Store", return_value=store):
            self.win = MainWindow()
        self.addCleanup(self.win.close)
        self.start = self.enterContext(patch("cw.ui.Engine.start"))
        self.clock = self.enterContext(patch("cw.ui.time"))
        self.clock.monotonic.return_value = 10
        self.win.toggle_run()

    def finish(self, reason):
        engine = self.win.engine
        engine._exit_reason = reason
        engine.finished.emit()

    def test_repeated_limits(self):
        for count, reason in enumerate(("take_profit", "stop_loss"), 1):
            old = self.win.engine
            now = self.clock.monotonic.return_value
            self.finish(reason)
            self.assertTrue(self.win._restart_timer.isActive())
            self.assertIn("15:00", self.win.message.text())
            self.clock.monotonic.return_value = now + 899.99
            self.win._restart_tick()
            self.assertEqual(self.start.call_count, count)
            self.clock.monotonic.return_value = now + 900
            self.win._restart_tick()
            self.win._restart_tick()
            self.assertEqual(self.start.call_count, count + 1)
            self.assertIsNot(old, self.win.engine)
            self.assertIs(old.store, self.win.engine.store)
            self.assertEqual(old.mode, self.win.engine.mode)

    def test_cancel(self):
        self.finish("stop_loss")
        self.win.toggle_run()
        self.clock.monotonic.return_value = 9999
        self.win._restart_tick()
        self.assertIsNone(self.win.engine)
        self.start.assert_called_once()

    def test_stop_before_finished_signal(self):
        self.win.toggle_run()
        self.finish("take_profit")
        self.assertIsNone(self.win.engine)

    def test_error(self):
        self.finish("click_refused")
        self.assertIsNone(self.win.engine)

    def test_close(self):
        self.finish("take_profit")
        self.win.close()
        self.assertFalse(self.win._restart_timer.isActive())
        self.assertIsNone(self.win.engine)
