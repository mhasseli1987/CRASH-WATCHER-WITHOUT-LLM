import tempfile
import unittest
from decimal import Decimal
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

    def test_fractional_settings_survive_restart(self):
        self.finish("user_stop")
        if self.win.mode != "classic":
            self.win.toggle_mode()
        self.win.stake_spin.setValue(0.5)
        for edit, value in zip(self.win.recovery_edits, ("۰٫۶", "0.7", "0,8", "1.1")):
            edit.setText(value)
        self.win.toggle_run()
        saved = Store(self.win.store.path)
        self.assertEqual(saved.get("base_stakes.classic"), "0.5")
        self.assertEqual(saved.get("classic_recovery_stakes"), ["0.6", "0.7", "0.8", "1.1"])
        self.finish("stop_loss")
        self.clock.monotonic.return_value += 900
        self.win._restart_tick()
        with patch.object(self.win.engine, "_field_anchor", return_value=((1, 1), {"x": 1})), \
                patch.object(self.win.engine, "_record"):
            stakes = self.win.engine._start_stakes(None, None)
        amounts = [stakes.amount] + [stakes.settle("loss") for _ in range(5)]
        self.assertEqual(amounts, list(map(Decimal, ["0.5", "0.6", "0.7", "0.8", "1.1", "0.5"])))

    def test_recovery_gap_cannot_start_with_stale_values(self):
        self.finish("user_stop")
        if self.win.mode != "classic":
            self.win.toggle_mode()
        self.win.recovery_edits[0].clear()
        self.win.recovery_edits[1].setText("0.7")
        self.win.toggle_run()
        self.assertIsNone(self.win.engine)
