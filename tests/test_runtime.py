import ctypes
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import cv2
import numpy as np
from mss.exception import ScreenShotError

from cw import clicker, window
from cw import engine as engine_mod
from cw.capture import Grabber
from cw.engine import Engine
from cw.ocr import Reader, parse_copied_cashout, parse_multiplier
from cw.rules import Decision
from cw.screen_calibration import color_button_name, read_history, read_result
from cw.settings import Store


class FakeUser32:
    """Only real user32 exports; no mouse/keyboard input reaches Windows."""
    def __init__(self):
        self.events = []

    def GetCursorPos(self, pointer):
        pointer._obj.x, pointer._obj.y = 12, 34
        return 1

    def SetCursorPos(self, x, y):
        self.events.append(('move', x, y))
        return 1

    def mouse_event(self, flags, *args):
        self.events.append(('mouse', flags))

    def keybd_event(self, vk, scan, flags, extra):
        self.events.append(('key', vk, flags))

    def SendInput(self, count, events, size):
        for event in events:
            key = event.data.key
            self.events.append(('literal', chr(key.scan), key.flags))
        return count


class RuntimeTests(unittest.TestCase):
    def test_trenball_moon_button_is_the_yellow_rule_color(self):
        self.assertEqual(color_button_name('Bet Moon (Next round)'), 'yellow')
        self.assertEqual(color_button_name('Bet Green (Next round)'), 'green')

    def test_turnbal_bet_state_reads_the_selected_color_button(self):
        store = Store(Path(__file__).parent / 'unused-test-settings.json')
        store.set('bet_point_monitor', 1)
        store.set('bet_points.green', [687, 859])
        engine = Engine(store, 'turnbal')
        image = np.zeros((48, 180, 3), dtype=np.uint8)
        grabber = SimpleNamespace(grab=Mock(return_value=image))
        reader = SimpleNamespace(read=Mock(return_value=('Bet Green (Next round)', None)))

        self.assertEqual(engine._bet_state(grabber, reader, 'green'), 'open')
        grabber.grab.assert_called_once_with(
            {'monitor': 1, 'x': 597, 'y': 835, 'width': 180, 'height': 48})

    def test_focus_game_window_selects_nanogames_and_verifies_foreground(self):
        class FakeFocusApi:
            def __init__(self):
                self.foreground = None
                self.shown = []
            def EnumWindows(self, callback, _):
                callback(101, 0)
                return 1
            def IsWindowVisible(self, hwnd): return hwnd == 101
            def GetWindowTextLengthW(self, hwnd): return len('Nanogames - Microsoft Edge')
            def GetWindowTextW(self, hwnd, buffer, _):
                ctypes.memmove(buffer, ctypes.create_unicode_buffer('Nanogames - Microsoft Edge'),
                               ctypes.sizeof(ctypes.create_unicode_buffer('Nanogames - Microsoft Edge')))
            def ShowWindow(self, hwnd, command): self.shown.append((hwnd, command))
            def SetForegroundWindow(self, hwnd): self.foreground = hwnd; return True
            def GetForegroundWindow(self): return self.foreground
        api = FakeFocusApi()
        with patch.object(clicker, 'user32', api), patch.object(clicker.time, 'sleep'):
            self.assertTrue(clicker.focus_game_window())
        self.assertEqual(api.shown, [(101, clicker.SW_RESTORE)])

    def test_both_modes_reach_windows_mouse_api(self):
        store = Store(Path(__file__).parent / 'unused-test-settings.json')
        store.set('edge_window', None)
        store.set('classic_bet_point', [100, 200])
        store.set('bet_points.red', [300, 400])
        store.set('bet_point_monitor', 1)
        grabber = SimpleNamespace(monitors=lambda: [{}, {'left': 50, 'top': 60}])
        for mode, expected in [('classic', (150, 260)), ('turnbal', (350, 460))]:
            with self.subTest(mode=mode):
                api = FakeUser32()
                engine = Engine(store, mode)
                engine._record = Mock()
                with patch.object(clicker, 'user32', api), patch.object(clicker.time, 'sleep'):
                    self.assertTrue(engine._click('red', grabber))
                self.assertEqual(api.events, [('move', *expected), ('mouse', 2),
                                             ('mouse', 4), ('move', 12, 34)])
                engine._record.assert_not_called()

    def test_classic_click_follows_the_live_button_and_ignores_an_unlabelled_box(self):
        store = Store(Path(__file__).parent / 'unused-test-settings.json')
        store.set('edge_window', dict(x=33, y=67, width=1377, height=905))
        store.set('classic_bet_point', None)
        engine = Engine(store, 'classic')
        engine._record = Mock()
        frame = np.zeros((453, 826, 3), dtype=np.uint8)
        button = cv2.imread(str(Path(engine_mod.__file__).parent / 'assets' / 'bet_next_round.png'))
        height, width = button.shape[:2]
        grabber = SimpleNamespace(monitors=lambda: [{}, {'left': 0, 'top': 0}],
                                  grab=lambda _: frame)
        with patch.object(engine_mod, 'focus_game_window', return_value=True), \
             patch.object(engine_mod, 'click_point') as click:
            for y in (100, 200):
                frame.fill(0)
                frame[y:y + height, 377:377 + width] = button
                self.assertTrue(engine._click('red', grabber))
                click.assert_called_with(410 + width // 2, 519 + y + height // 2, True)
            frame[200:200 + height, 377:377 + width] = (0, 180, 90)
            self.assertFalse(engine._click('red', grabber))
            self.assertEqual(click.call_count, 2)

    def test_stake_typing_keeps_the_point_and_drops_the_trailing_zeros(self):
        api = FakeUser32()
        with patch.object(clicker, 'user32', api), patch.object(clicker.time, 'sleep'):
            clicker.set_numeric_value(100, 200, Decimal('0.400000000'))
        keys = [e for e in api.events if e[0] in ('key', 'literal')]
        self.assertEqual(keys[4:-2], [('literal', c, flag) for c in '0.4' for flag in (4, 6)])
        self.assertEqual(keys[1], ('key', 0x41, 0))
        self.assertEqual(keys[-1], ('key', 0x09, 2))
        api.events.clear()
        with patch.object(clicker, 'user32', api), patch.object(clicker.time, 'sleep'):
            clicker.set_numeric_value(100, 200, 16)
        self.assertEqual([e[1] for e in api.events if e[0] == 'literal' and e[2] == 4], ['1', '6'])

    def test_decimal_point_lost_blocks_staging_and_final_check(self):
        store = Store(Path(__file__).parent / 'unused-test-settings.json')
        store.set('live_bets', True)
        engine = Engine(store, 'classic')
        engine._record = Mock()
        engine._field_anchor = Mock(return_value=((50, 20), {'monitor': 1}))
        engine._amount_field_text = Mock(return_value='N 5.000000/2')
        grabber = SimpleNamespace(monitors=lambda: [{}, {'left': 0, 'top': 0}])
        with patch.object(engine_mod, 'set_numeric_value') as typed, \
             patch.object(engine_mod, 'copy_field_text', return_value=None), \
             patch.object(engine_mod.time, 'sleep'):
            with self.assertRaises(engine_mod.StakeMismatch):
                engine._set_amount(Decimal('0.5'), grabber, Mock())
            typed.assert_called_once()
            with self.assertRaises(engine_mod.StakeMismatch):
                engine._confirm_classic_amount(grabber, Mock(), Decimal('0.5'))
            engine._amount_field_text.return_value = 'N 0.500000/2'
            engine._confirm_classic_amount(grabber, Mock(), Decimal('0.5'))

    def test_cursor_failure_never_sends_click_and_keeps_error_code(self):
        api = FakeUser32()
        def fail(*args):
            ctypes.set_last_error(5)
            return 0
        api.SetCursorPos = fail
        with patch.object(clicker, 'user32', api):
            with self.assertRaises(OSError) as caught:
                clicker.click_point(100, 200)
        self.assertEqual(caught.exception.winerror, 5)
        self.assertEqual(api.events, [])

    def test_capture_recreates_invalid_gdi_session(self):
        first, second = Mock(), Mock()
        for session in (first, second):
            session.monitors = [{'left': 0, 'top': 0}]
        first.grab.side_effect = ScreenShotError('BitBlt')
        second.grab.return_value = np.ones((3, 4, 4), dtype=np.uint8)
        with patch('cw.capture.mss.mss', side_effect=[first, second]), patch('cw.capture.time.sleep'):
            pixels = Grabber().grab({'x': 0, 'y': 0, 'width': 4, 'height': 3})
        self.assertEqual(pixels.shape, (3, 4, 3))
        first.close.assert_called_once()
        second.close.assert_not_called()

    def test_persistent_capture_failure_stops_after_three_attempts(self):
        sessions = [Mock() for _ in range(3)]
        for session in sessions:
            session.monitors = [{'left': 0, 'top': 0}]
            session.grab.side_effect = ScreenShotError('BitBlt')
        with patch('cw.capture.mss.mss', side_effect=sessions) as factory, patch('cw.capture.time.sleep'):
            with self.assertRaises(ScreenShotError):
                Grabber().grab({'width': 4, 'height': 3})
        self.assertEqual(factory.call_count, 3)
        for session in sessions:
            session.close.assert_called_once()

    def test_line_read_does_not_disable_next_full_detection(self):
        reader = Reader.__new__(Reader)
        reader._engine = Mock(return_value=SimpleNamespace(txts=['Bang @5.22x'], scores=[.99]))
        pixels = np.zeros((70, 260, 3), dtype=np.uint8)
        self.assertEqual(reader.read(pixels, single_line=True)[0], 'Bang @5.22x')
        reader._engine.assert_called_with(pixels, use_det=False, use_cls=False)
        reader.read(pixels)
        reader._engine.assert_called_with(pixels, use_det=True, use_cls=True)

    def test_stale_state_templates_are_rebased_to_the_current_region(self):
        store = Store(Path(__file__).parent / 'unused-test-settings.json')
        store.set('result_region', {'monitor': 1, 'x': 400, 'y': 420,
                                    'width': 260, 'height': 70})
        with tempfile.TemporaryDirectory() as folder:
            image = np.zeros((220, 403, 3), dtype=np.uint8)
            image[57:127, 126:386] = 255
            cv2.imwrite(str(Path(folder) / 'bang.png'), image)
            with patch('cw.engine.CAL_DIR', Path(folder)), \
                 patch('cw.engine.CAL_META', Path(folder) / 'meta.json'):
                templates = Engine(store, 'classic')._load_templates()
                self.assertEqual(templates['bang'].shape, (32, 64))
                store.set('result_region', {'monitor': 1, 'x': 100, 'y': 100,
                                            'width': 260, 'height': 70})
                self.assertEqual(Engine(store, 'classic')._load_templates(), {})

    def test_unchanged_history_skips_expensive_ocr_but_changes_are_read(self):
        store = Store(Path(__file__).parent / 'unused-test-settings.json')
        store.set('history_region', {'width': 20, 'height': 10})
        engine = Engine(store, 'classic')
        grabber = Mock()
        grabber.grab.return_value = np.zeros((10, 20, 3), dtype=np.uint8)
        reader = Mock()
        reader.read.return_value = ('1.20x 2.30x', [])
        first = engine._read_charts(grabber, reader)
        self.assertEqual(engine._read_charts(grabber, reader), first)
        self.assertEqual(reader.read.call_count, 1)
        grabber.grab.return_value = np.ones((10, 20, 3), dtype=np.uint8)
        reader.read.return_value = ('2.30x 4.50x', [])
        self.assertEqual(engine._read_charts(grabber, reader)[-1][0], 4.5)
        self.assertEqual(reader.read.call_count, 2)

    def test_saved_edge_window_is_reused_only_when_already_in_place(self):
        saved = {'x': 33, 'y': 67, 'width': 1377, 'height': 905}
        self.assertTrue(window._matches(dict(saved, x=34), saved))
        self.assertFalse(window._matches(dict(saved, x=60), saved))
        self.assertFalse(window.place_game_window(None))
        self.assertFalse(window.place_game_window({'width': 0}))


    def test_turnbal_stages_the_cashout_like_classic(self):
        store = Store(Path(__file__).parent / 'unused-test-settings.json')
        store.set_enabled('turnbal', 'cashout', True)
        store.set('mode_regions.turnbal.auto_cashout_region',
                  {'monitor': 1, 'x': 10, 'y': 20, 'width': 120, 'height': 30})
        store.set('mode_regions.turnbal.amount_region',
                  {'monitor': 1, 'x': 10, 'y': 60, 'width': 120, 'height': 30})
        engine = Engine(store, 'turnbal')
        engine._record = Mock()
        with patch.object(Engine, '_set_cashout', return_value=True) as cashout, \
             patch.object(Engine, '_set_amount', return_value=True):
            engine._stage_entry(Decision('x', 'green', 1.6), Decimal('2'), Mock(), Mock())
        cashout.assert_called_once()
        self.assertEqual(cashout.call_args[0][0], 1.6)

    def test_turnbal_with_auto_cashout_enabled_requires_a_cashout_region(self):
        store = Store(Path(__file__).parent / 'unused-test-settings.json')
        store.set_enabled('turnbal', 'cashout', True)
        store.set('edge_window', None)
        store.set('mode_regions.turnbal.auto_cashout_region', None)
        store.set('classic_auto_cashout_region', None)
        engine = Engine(store, 'turnbal')
        engine._record = Mock()
        with patch.object(Engine, '_set_amount') as amount:
            with self.assertRaisesRegex(ValueError, 'Auto cash out'):
                engine._stage_entry(Decision('x', 'green', 1.6), Decimal('2'), Mock(), Mock())
        amount.assert_not_called()
        engine._record.assert_called_once_with('cashout_region_missing')

    def test_cashout_field_follows_the_mode_region(self):
        store = Store(Path(__file__).parent / 'unused-test-settings.json')
        classic = {'monitor': 1, 'x': 100, 'y': 200, 'width': 300, 'height': 40}
        turnbal = {'monitor': 1, 'x': 10, 'y': 20, 'width': 120, 'height': 30}
        store.set('classic_auto_cashout_region', classic)
        store.set('mode_regions.turnbal.auto_cashout_region', turnbal)
        grabber = SimpleNamespace(monitors=lambda: [{}, {'left': 0, 'top': 0}])
        engine = Engine(store, 'turnbal')
        engine._record = Mock()
        with patch.object(engine_mod, 'set_numeric_value') as typed, \
             patch.object(Engine, '_read_cashout', return_value=1.6), \
             patch.object(engine_mod.time, 'sleep'):
            self.assertTrue(engine._set_cashout(1.6, grabber, Mock()))
        x, y = typed.call_args[0][:2]
        self.assertGreaterEqual(x, turnbal['x'])
        self.assertLess(x, turnbal['x'] + turnbal['width'])

    def test_cashout_readback_falls_back_to_exact_clipboard_for_merged_ocr_digits(self):
        store = Store(Path(__file__).parent / 'unused-test-settings.json')
        store.set('live_bets', True)
        engine = Engine(store, 'classic')
        engine._record = Mock()
        engine._field_anchor = Mock(return_value=((50, 20), {'monitor': 1}))
        engine._read_cashout = Mock(return_value=1.7)
        grabber = SimpleNamespace(monitors=lambda: [{}, {'left': 0, 'top': 0}])
        with patch.object(engine_mod, 'set_numeric_value') as typed, \
             patch.object(engine_mod, 'copy_field_text', return_value='1.71') as copied, \
             patch.object(engine_mod.time, 'sleep'):
            self.assertTrue(engine._set_cashout(1.71, grabber, Mock()))
        typed.assert_called_once_with(50, 20, 1.71)
        copied.assert_called_once_with(50, 20)
        engine._record.assert_called_with(
            'auto_cashout_setting', target=1.71, readback=1.71,
            verified=True, source='clipboard')

    def test_cashout_clipboard_mismatch_is_not_accepted(self):
        store = Store(Path(__file__).parent / 'unused-test-settings.json')
        store.set('live_bets', True)
        engine = Engine(store, 'classic')
        engine._record = Mock()
        engine._field_anchor = Mock(return_value=((50, 20), {'monitor': 1}))
        engine._read_cashout = Mock(return_value=1.7)
        grabber = SimpleNamespace(monitors=lambda: [{}, {'left': 0, 'top': 0}])
        with patch.object(engine_mod, 'set_numeric_value'), \
             patch.object(engine_mod, 'copy_field_text', return_value='1.70') as copied, \
             patch.object(engine_mod.time, 'sleep'):
            self.assertFalse(engine._set_cashout(1.71, grabber, Mock()))
        self.assertEqual(copied.call_count, 2)
        args = engine._record.call_args
        self.assertFalse(args.kwargs['verified'])
        self.assertEqual(args.kwargs['readback'], 1.7)

    def test_copied_cashout_parser_accepts_field_and_page_text(self):
        self.assertEqual(parse_copied_cashout('1.71'), 1.71)
        self.assertEqual(parse_copied_cashout(' 1,71\r\n'), 1.71)
        page = ('Amount\r\nAuto cash out\r\nChance  57.89%\r\n1.71\r\n×\r\n'
                'BankrollDOGE')
        self.assertEqual(parse_copied_cashout(page), 1.71)
        self.assertIsNone(parse_copied_cashout('1.71 2.0'))
        self.assertIsNone(parse_copied_cashout(''))

    def test_readable_cashout_mismatch_skips_the_slow_second_ocr_pass(self):
        engine = Engine(Store(Path(__file__).parent / 'unused-test-settings.json'), 'classic')
        grabber = SimpleNamespace(grab=lambda _: np.zeros((28, 150, 3), dtype=np.uint8))
        reader = SimpleNamespace(read_line=Mock(return_value='1.7'),
                                 read=Mock(side_effect=AssertionError('slow pass')))
        region = {'monitor': 1, 'x': 0, 'y': 0, 'width': 150, 'height': 28}
        self.assertEqual(engine._read_cashout(grabber, reader, region, 1.71), 1.7)
        reader.read.assert_not_called()

    def test_stake_readback_falls_back_to_exact_clipboard_for_noisy_ocr(self):
        store = Store(Path(__file__).parent / 'unused-test-settings.json')
        store.set('live_bets', True)
        engine = Engine(store, 'classic')
        engine._record = Mock()
        engine._field_anchor = Mock(return_value=((50, 20), {'monitor': 1}))
        engine._amount_field_text = Mock(return_value='1.00000000 /2 D X')
        grabber = SimpleNamespace(monitors=lambda: [{}, {'left': 0, 'top': 0}])
        with patch.object(engine_mod, 'set_numeric_value') as typed, \
             patch.object(engine_mod, 'copy_field_text', return_value='5.00000000') as copied, \
             patch.object(engine_mod.time, 'sleep'):
            self.assertTrue(engine._set_amount('5', grabber, Mock()))
        typed.assert_called_once_with(50, 20, '5')
        copied.assert_called_once_with(50, 20)
        engine._record.assert_called_with(
            'stake_setting', amount='5', verified=True,
            readback='5.00000000', source='clipboard')

    def test_stake_clipboard_mismatch_is_not_accepted(self):
        store = Store(Path(__file__).parent / 'unused-test-settings.json')
        store.set('live_bets', True)
        engine = Engine(store, 'classic')
        engine._record = Mock()
        engine._field_anchor = Mock(return_value=((50, 20), {'monitor': 1}))
        engine._amount_field_text = Mock(return_value='1.00000000 /2 D X')
        grabber = SimpleNamespace(monitors=lambda: [{}, {'left': 0, 'top': 0}])
        with patch.object(engine_mod, 'set_numeric_value'), \
             patch.object(engine_mod, 'copy_field_text', return_value='1.00000000') as copied, \
             patch.object(engine_mod.time, 'sleep'):
            self.assertFalse(engine._set_amount('5', grabber, Mock()))
        self.assertEqual(copied.call_count, 3)
        args = engine._record.call_args
        self.assertFalse(args.kwargs['verified'])
        self.assertEqual(args.kwargs['readback'], '1.00000000')

    def test_final_stake_check_uses_exact_clipboard_when_ocr_is_noisy(self):
        store = Store(Path(__file__).parent / 'unused-test-settings.json')
        store.set('live_bets', True)
        engine = Engine(store, 'classic')
        engine._record = Mock()
        engine._field_anchor = Mock(return_value=((50, 20), {'monitor': 1}))
        engine._amount_field_text = Mock(return_value='1.00000000 /2 D X')
        grabber = SimpleNamespace(monitors=lambda: [{}, {'left': 0, 'top': 0}])
        with patch.object(engine_mod, 'copy_field_text', return_value='5.00000000'), \
             patch.object(engine_mod.time, 'sleep'):
            engine._confirm_classic_amount(grabber, Mock(), Decimal('5'))
        engine._record.assert_not_called()
        with patch.object(engine_mod, 'copy_field_text', return_value='1.00000000'), \
             patch.object(engine_mod.time, 'sleep'):
            with self.assertRaises(engine_mod.StakeMismatch):
                engine._confirm_classic_amount(grabber, Mock(), Decimal('5'))

    def test_copy_field_text_restores_the_previous_clipboard(self):
        api = FakeUser32()
        with patch.object(clicker, 'user32', api), \
             patch.object(clicker, 'get_clipboard_text', side_effect=['old', '1.71']), \
             patch.object(clicker, 'set_clipboard_text', return_value=True) as restored, \
             patch.object(clicker.time, 'sleep'):
            self.assertEqual(clicker.copy_field_text(100, 200), '1.71')
        self.assertEqual(restored.call_count, 2)
        self.assertTrue(restored.call_args_list[0].args[0].startswith('__crash_watcher_clipboard_'))
        self.assertEqual(restored.call_args_list[1].args[0], 'old')
        keys = [event for event in api.events if event[0] == 'key']
        self.assertIn(('key', 0x11, 0), keys)
        self.assertIn(('key', 0x41, 0), keys)
        self.assertIn(('key', 0x43, 0), keys)
        with patch.object(clicker, 'user32', api), \
             patch.object(clicker, 'get_clipboard_text', side_effect=[None, '1.71']), \
             patch.object(clicker, 'set_clipboard_text', return_value=True) as marked, \
             patch.object(clicker.time, 'sleep'):
            self.assertEqual(clicker.copy_field_text(100, 200), '1.71')
        self.assertEqual(marked.call_count, 1)
        self.assertTrue(marked.call_args.args[0].startswith('__crash_watcher_clipboard_'))

    def test_copy_field_text_does_not_return_a_stale_clipboard_when_copy_fails(self):
        api = FakeUser32()
        marker = {}

        def fake_set(text):
            if text.startswith('__crash_watcher_clipboard_'):
                marker['value'] = text
            return True

        values = iter(['old'] + [None])
        def fake_get():
            if 'value' in marker:
                return marker['value']
            return next(values, marker.get('value'))
        with patch.object(clicker, 'user32', api), \
             patch.object(clicker, 'get_clipboard_text', side_effect=fake_get), \
             patch.object(clicker, 'set_clipboard_text', side_effect=fake_set) as setter, \
             patch.object(clicker.time, 'sleep'):
            self.assertIsNone(clicker.copy_field_text(100, 200))
        self.assertEqual(setter.call_args_list[-1].args[0], 'old')

    def test_field_anchor_tracks_a_recognized_label_when_the_panel_moves(self):
        store = Store(Path(__file__).parent / 'unused-test-settings.json')
        store.set('edge_window', dict(x=33, y=67, width=600, height=400))
        engine = Engine(store, 'classic')
        frame = np.zeros((400, 600, 3), dtype=np.uint8)
        label = np.zeros((22, 100, 3), dtype=np.uint8)
        cv2.putText(label, 'Auto cash out', (1, 16), cv2.FONT_HERSHEY_SIMPLEX,
                    .4, (255, 255, 255), 1)
        grabber = SimpleNamespace(grab=lambda _: frame)
        reader = SimpleNamespace(read_boxes=Mock(return_value=[('Auto cash out', (130, 30, 100, 22))]))
        for offset in (30, 110):
            frame.fill(0)
            y = int(400 * engine_mod.FIELD_LABEL_TOP) + offset
            frame[y:y + 22, 130:230] = label
            point, _ = engine._field_anchor(grabber, reader, 'cashout')
            self.assertEqual(point, (203, 67 + y + 22 + engine_mod.FIELD_LABEL_GAP))
        reader.read_boxes.assert_called_once()

    def test_auto_history_uses_each_visible_card_at_its_current_height(self):
        for y in (22, 107):
            image = np.zeros((150, 445, 3), dtype=np.uint8)
            for x in range(20, 400, 70):
                cv2.circle(image, (x, y), 7, (0, 170, 80), -1)
            samples = ['2.46x', '1.25x', '9.30x', '1.54x', '14.78x', '1.15x']
            reader = SimpleNamespace(read_line=Mock(side_effect=samples))
            self.assertEqual(read_history(image, 6, reader), [2.46, 1.25, 9.3, 1.54, 14.78, 1.15])
            reader.read_line.side_effect = ['', *samples]
            self.assertEqual(read_history(image, 6, reader), [2.46, 1.25, 9.3, 1.54, 14.78, 1.15])
            reader.read_line.side_effect = ['', '']
            self.assertEqual(read_history(image, 6, reader), [])

    def test_history_accepts_ocr_lookalike_digits_so_one_card_never_blocks_a_cycle(self):
        # The tiny card font used to read 1 as l ("1.2lx", "2.3lx"), which
        # made one card unparseable and hid every later history row.
        image = np.zeros((150, 445, 3), dtype=np.uint8)
        for x in range(20, 400, 70):
            cv2.circle(image, (x, 22), 7, (0, 170, 80), -1)
        reader = SimpleNamespace(read_line=Mock(
            side_effect=['1.2lx', '2.3lx', 'l.14x', '2.55x', 'l.8lx', '1.OOx']))
        self.assertEqual(read_history(image, 6, reader), [1.21, 2.31, 1.14, 2.55, 1.81, 1.0])
        self.assertEqual(parse_multiplier('1.2lx'), 1.21)
        self.assertEqual(parse_multiplier('l.OOx'), 1.0)

    def test_auto_result_rejects_multipliers_with_a_missing_decimal_separator(self):
        image = np.zeros((200, 400, 3), dtype=np.uint8)
        cv2.putText(image, '9.61x', (123, 108), cv2.FONT_HERSHEY_SIMPLEX, 1.6,
                    (255, 255, 255), 3)
        reader = SimpleNamespace(read_line=Mock(return_value='961x'))
        self.assertEqual(read_result(image, reader), (None, None, ''))
        reader.read_line.return_value = '9.61x'
        self.assertEqual(read_result(image, reader), (9.61, 'run', '9.61x'))

if __name__ == '__main__':
    unittest.main()
