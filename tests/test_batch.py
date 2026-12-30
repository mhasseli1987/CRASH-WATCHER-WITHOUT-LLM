import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import numpy as np

from cw.batch import Batch
from cw.engine import Engine
from cw.settings import Store
from cw.stakes import StakeProgression
from cw.ocr import amount_matches, parse_amount, parse_wallet

def new_store():
    store = Store(Path(__file__).parent / "unused-test-settings.json")
    for mode in ('classic', 'turnbal'):
        store.set(f'rules.{mode}.cashout', False)
    return store


def pair(v):
    return (v, 'red' if v < 2 else 'green')


class BatchTests(unittest.TestCase):
    def test_turnbal_history_gates_clicks_and_waits_for_delayed_credit(self):
        for mismatch in (False, True):
            with self.subTest(mismatch=mismatch):
                store = new_store()
                store.set('history_scan_region', {'width': 100})
                store.set('observe_count', 6)
                store.set('play_count', 2)
                store.set('rules.turnbal.yellow', False)
                store.set('edge_window', None)
                store.set('color_forecast.enabled', False)
                engine = Engine(store, 'turnbal')
                engine._place_game_window = lambda: None
                clock, clicks, events = [0.0], [], []
                seq = [pair(1 + i * .01) for i in range(40)]
                def index():
                    return int(clock[0] // 10)
                engine._read_charts = lambda *_: seq[index():index()+6]
                stakes = StakeProgression('0.5', max_doublings=4)
                engine._start_stakes = lambda *_: stakes
                engine._stage_entry = lambda *_: None
                engine._button_text = lambda *args: 'bet ' + args[-1]
                engine._chart_result = lambda *_: (1.3, 'bang', 'Bang')
                engine._record = lambda event, **data: events.append(event)
                def balance(*_):
                    if index() < 2:
                        return 3.5
                    if mismatch:
                        return 2.5
                    if index() == 2:
                        return 3.0
                    return 2.0 if clock[0] < 30.8 else 3.98
                engine._read_balance = balance
                def click(*_):
                    clicks.append((index(), stakes.amount))
                    if len(clicks) == 3:
                        engine.stop()
                    return True
                engine._click = click
                def sleep(seconds):
                    clock[0] += seconds
                    self.assertLess(clock[0], 38)
                with patch('cw.engine.Grabber'), patch('cw.engine.Reader'), \
                     patch('cw.engine.focus_game_window', return_value=True), \
                     patch('cw.engine.time.monotonic', lambda: clock[0]), \
                     patch('cw.engine.time.sleep', sleep):
                    engine._run_batch()
                if mismatch:
                    self.assertEqual(clicks, [(1, Decimal('.5'))])
                    self.assertIn('round_unknown', events)
                else:
                    self.assertEqual(clicks, [(1, Decimal('.5')), (2, 1), (3, Decimal('.5'))])

    def test_turnbal_caps_the_target_like_classic(self):
        batch = Batch(6, 6)
        batch.observe([pair(1.2 + i * .1) for i in range(6)])
        batch.prepare('turnbal', lambda _: False, 1.9)
        self.assertAlmostEqual(batch.next.target, 1.5)

    def test_requires_ten_and_target_uses_baseline(self):
        batch = Batch()
        batch.observe([pair(1.2 + i * .1) for i in range(6)])
        batch.prepare('classic', lambda _: False, 1.9)
        self.assertEqual(batch.plan, ())
        batch.observe([pair(1.2 + i * .1) for i in range(4, 10)])
        batch.prepare('classic', lambda _: False, 1.9)
        self.assertAlmostEqual(batch.next.target, 1.5)

    def test_short_observation_window_does_not_stop_the_run(self):
        # observe_count below four has no fourth smallest sample to cap with.
        batch = Batch(1, 3)
        batch.observe([pair(2.4)])
        batch.prepare('classic', lambda _: False, 1.9)
        self.assertAlmostEqual(batch.next.target, 1.9)
        short = Batch(4, 3)
        short.observe([pair(1.2), pair(1.3), pair(1.4), pair(1.5)])
        short.prepare('classic', lambda _: False, 1.9)
        self.assertAlmostEqual(short.next.target, 1.5)

    def test_stop_prevents_click(self):
        engine = Engine(new_store(), 'turnbal')
        engine.stop()
        with patch('cw.engine.click_point') as send:
            self.assertFalse(engine._click('red', None))
            send.assert_not_called()

    def test_run_stops_if_nanogames_cannot_be_brought_forward(self):
        engine = Engine(new_store(), 'classic')
        engine._record = lambda *_args, **_kwargs: None
        messages = []
        engine.message.connect(messages.append)
        with patch('cw.engine.focus_game_window', return_value=False), \
             patch('cw.engine.Grabber', side_effect=AssertionError('must stop before capture')):
            engine._run_batch()
        self.assertIn('پیش‌زمینه نیست', messages[-1])

    def test_auto_cashout_failed_readback(self):
        engine = Engine(new_store(), 'classic')
        engine._record = lambda *_args, **_kwargs: None
        engine.store.set('classic_auto_cashout_region', {'monitor':1, 'x':571, 'y':868, 'width':297, 'height':42})
        class Fake:
            def monitors(self):
                return [{}, {'left': 0, 'top': 0}]
            def grab(self, region):
                return None
            def read(self, area):
                return '100.00x', []
        with patch('cw.engine.set_numeric_value') as set_value, \
             patch.object(Engine, '_clipboard_cashout', return_value=None):
            self.assertFalse(engine._set_cashout(1.9, Fake(), Fake()))
            set_value.assert_called()

    def test_doubled_stake_is_typed_once_and_survives_a_missed_read(self):
        engine = Engine(new_store(), 'classic')
        engine._record = lambda *_args, **_kwargs: None
        engine.store.set('mode_regions.classic.amount_region',
                         {'monitor': 1, 'x': 268, 'y': 877, 'width': 130, 'height': 25})
        typed = []
        # The field still shows the old stake, then OCR misses once, then the
        # doubled value comes back with the junk words the tiny crop produces.
        reads = iter(['0.2', '', 'E Iivite 0.400000000'])
        engine._amount_field_text = lambda *_args: next(reads)

        class Fake:
            def monitors(self):
                return [{}, {'left': 0, 'top': 0}]

        with patch('cw.engine.set_numeric_value',
                   side_effect=lambda _x, _y, value: typed.append(value)), \
             patch('cw.engine.time.sleep'):
            self.assertTrue(engine._set_amount(Decimal('0.400000000'), Fake(), Fake()))
        self.assertEqual(typed, [Decimal('0.400000000')])

    def test_overlap_duplicates_and_freeze(self):
        batch = Batch()
        seq = [pair(1 + i * .13) for i in range(20)]
        batch.observe(seq[:6])
        for _ in range(10):
            self.assertEqual(batch.observe(seq[:6]), [])
        self.assertEqual(len(batch.samples), 6)
        self.assertEqual(batch.observe(seq[4:10]), seq[6:10])
        batch.prepare('turnbal', lambda _: False, 1.9)
        self.assertEqual(len(batch.plan), 6)
        batch.observe(seq[5:11])
        self.assertEqual(batch.samples, seq[:10])
        self.assertEqual(batch.observe([pair(50), pair(60)]), [])

    def test_continuous_cycles_with_loss_double_win_reset(self):
        for mode in ('turnbal', 'classic'):
            with self.subTest(mode=mode):
                clock = [0.0]
                clicks, events, amounts = [], [], []
                seq = [pair(1.2 + i * .17) for i in range(60)]
                store = new_store()
                store.set('edge_window', None)
                store.set(f'rules.{mode}.cashout', True)
                engine = Engine(store, mode)
                engine._place_game_window = lambda: None
                def read_charts(*_):
                    entries_count = len(clicks)
                    if entries_count % 6:
                        raise AssertionError('history read during frozen six-round plan')
                    return seq[int(clock[0] // 5):int(clock[0] // 5) + 6]
                engine._read_charts = read_charts
                engine._click = lambda color, _: clicks.append((clock[0], color)) or True
                def record(event, **data):
                    events.append((event, data))
                    if event == 'batch_finished' and data['cycle'] == 2:
                        engine.stop()
                engine._record = record
                engine._start_stakes = lambda *_: StakeProgression('0.00000001')
                cashout_writes = []
                engine._set_cashout = lambda target, *_: cashout_writes.append(target) or True
                engine._set_amount = lambda amount, *_: amounts.append(amount) or True
                engine._amount_field_text = lambda *_: format(amounts[-1], 'f')
                outcomes = ['loss'] * 5 + ['win', 'loss', 'loss', 'win', 'loss', 'win', 'win']
                targets = []
                engine.decision.connect(
                    lambda _title, _color, target: targets.append(target))
                def balance(*_):
                    """Wallet that pays exactly like the real one, settled by round."""
                    total = Decimal('1000')
                    stake = Decimal('0.00000001')
                    for i, (t, _color) in enumerate(clicks):
                        if int(clock[0] // 5) > int(t // 5):
                            if outcomes[i] == 'win':
                                total += stake * Decimal(str(targets[i] - 1))
                                stake = Decimal('0.00000001')
                            else:
                                total -= stake
                                stake = Decimal('0.00000001') if stake == Decimal('0.00000032') else stake * 2
                    return float(total)
                engine._read_balance = balance
                class FakeGrabber:
                    def grab(self, region): return 'result'
                class FakeReader:
                    def read(self, area, **kwargs):
                        index = int(clock[0] // 5)
                        if clock[0] % 5 < 3:
                            return f'Bang @{seq[index + 5][0]:.2f}x', []
                        return '2.00x', []
                def sleep(seconds):
                    clock[0] += seconds
                    if clock[0] > 180:
                        raise AssertionError('engine failed to stop')
                with patch('cw.engine.Grabber', FakeGrabber), patch('cw.engine.Reader', FakeReader), \
                     patch('cw.engine.focus_game_window', return_value=True), \
                     patch('cw.engine.time.monotonic', lambda: clock[0]), patch('cw.engine.time.sleep', sleep):
                    engine._run_batch()
                entries = [data for event, data in events if event == 'entry_click']
                settled = [data for event, data in events if event == 'outcome_confirmed']
                self.assertEqual(len(entries), 12)
                self.assertEqual([d['cycle'] for d in entries], [1]*6 + [2]*6)
                self.assertEqual([d['number'] for d in entries], [1,2,3,4,5,6]*2)
                self.assertEqual([Decimal(d['stake']) for d in entries[:6]],
                                 [Decimal('.00000001') * n for n in (1, 2, 4, 8, 16, 32)])
                self.assertEqual([Decimal(d['stake']) for d in entries[6:]],
                                 [Decimal('.00000001') * n for n in (1, 2, 4, 1, 2, 1)])
                targets = [1.90, 1.70, 1.60, 1.40, 1.35, 1.25,
                           1.90, 1.70, 1.60, 1.90, 1.70, 1.90]
                self.assertEqual([d['target'] for d in entries], targets)
                self.assertEqual(cashout_writes, targets)
                self.assertEqual(amounts, [Decimal(d['stake']) for d in entries])
                self.assertEqual([d['outcome'] for d in settled], outcomes)
                self.assertEqual(int(clicks[6][0]//5) - int(clicks[5][0]//5), 11)
                self.assertEqual(len(clicks), 12)

    def test_a_losing_ladder_extends_past_the_cycle_round_count(self):
        clock = [0.0]
        clicks, events, amounts = [], [], []
        seq = [pair(1.2 + i * .17) for i in range(60)]
        store = new_store()
        store.set('edge_window', None)
        store.set('observe_count', 6)
        store.set('play_count', 3)
        store.set('rules.classic.cashout', True)
        engine = Engine(store, 'classic')
        engine._place_game_window = lambda: None
        engine._read_charts = lambda *_: seq[int(clock[0] // 5):int(clock[0] // 5) + 6]
        engine._click = lambda color, _: clicks.append((clock[0], color)) or True
        def record(event, **data):
            events.append((event, data))
            if event == 'batch_finished' and data['cycle'] == 1:
                engine.stop()
        engine._record = record
        engine._start_stakes = lambda *_: StakeProgression('0.00000001')
        cashout_writes = []
        engine._set_cashout = lambda target, *_: cashout_writes.append(target) or True
        engine._set_amount = lambda amount, *_: amounts.append(amount) or True
        engine._amount_field_text = lambda *_: format(amounts[-1], 'f')
        outcomes = ['loss'] * 3 + ['win'] * 5
        targets = []
        engine.decision.connect(
            lambda _title, _color, target: targets.append(target))
        def balance(*_):
            total = Decimal('1000')
            stake = Decimal('0.00000001')
            for i, (t, _color) in enumerate(clicks):
                if int(clock[0] // 5) > int(t // 5):
                    if outcomes[i] == 'win':
                        total += stake * Decimal(str(targets[i] - 1))
                        stake = Decimal('0.00000001')
                    else:
                        total -= stake
                        stake = Decimal('0.00000001') if stake == Decimal('0.00000032') else stake * 2
            return float(total)
        engine._read_balance = balance
        class FakeGrabber:
            def grab(self, region): return 'result'
        class FakeReader:
            def read(self, area, **kwargs):
                index = int(clock[0] // 5)
                if clock[0] % 5 < 3:
                    return f'Bang @{seq[index + 5][0]:.2f}x', []
                return '2.00x', []
        def sleep(seconds):
            clock[0] += seconds
            if clock[0] > 180:
                raise AssertionError('engine failed to stop')
        with patch('cw.engine.Grabber', FakeGrabber), patch('cw.engine.Reader', FakeReader), \
             patch('cw.engine.focus_game_window', return_value=True), \
             patch('cw.engine.time.monotonic', lambda: clock[0]), patch('cw.engine.time.sleep', sleep):
            engine._run_batch()
        entries = [data for event, data in events if event == 'entry_click']
        self.assertEqual([ext for event, ext in events if event == 'ladder_extended'],
                         [{'cycle': 1, 'losses': 3, 'extra': 3, 'rounds': 6}])
        # سه دست برنامه + یک دست تمدید؛ برد همان‌جا پله را می‌بندد.
        self.assertEqual(len(entries), 4)
        self.assertEqual([d['number'] for d in entries], [1, 2, 3, 4])
        self.assertEqual([Decimal(d['stake']) for d in entries],
                         [Decimal('.00000001') * n for n in (1, 2, 4, 8)])
        self.assertEqual([d['target'] for d in entries],
                         [1.90, 1.70, 1.60, 1.40])
        self.assertEqual(cashout_writes, [d['target'] for d in entries])
        finished = [data for event, data in events if event == 'batch_finished']
        self.assertEqual(finished, [{'cycle': 1, 'rounds_observed': 3}])

    def test_classic_fixed_five_hand_program_ignores_win_loss_for_stages(self):
        clock = [0.0]
        clicks, events, amounts, cashout_writes = [], [], [], []
        seq = [pair(1.2 + i * .17) for i in range(80)]
        store = new_store()
        store.set('edge_window', None)
        store.set('observe_count', 6)
        store.set('play_count', 5)
        store.set('base_stakes.classic', '0.5')
        store.set('mode_regions.classic.amount_region',
                  {'monitor': 1, 'x': 0, 'y': 0, 'width': 10, 'height': 5})
        store.set('classic_cashout_stages', [1.22, 1.48, 1.71, 1.22, 1.35])
        store.set('classic_recovery_stakes', ['0.6', '0.7', '0.9', '1.1'])
        store.set('rules.classic.cashout', True)
        engine = Engine(store, 'classic')
        engine._place_game_window = lambda: None
        engine._read_charts = lambda *_: seq[int(clock[0] // 5):int(clock[0] // 5) + 6]
        engine._click = lambda color, _: clicks.append((clock[0], color)) or True

        def record(event, **data):
            events.append((event, data))
            if event == 'batch_finished' and data['cycle'] == 2:
                engine.stop()

        engine._record = record
        engine._set_cashout = lambda target, *_: cashout_writes.append(target) or True
        engine._set_amount = lambda amount, *_: amounts.append(Decimal(amount)) or True
        engine._amount_field_text = lambda *_: format(amounts[-1], 'f')
        outcomes = ['win', 'loss', 'win', 'loss', 'win',
                    'loss', 'loss', 'loss', 'loss', 'loss']
        targets = []
        engine.decision.connect(
            lambda _title, _color, target: targets.append(target))

        def balance(*_):
            total = Decimal('1000')
            for i, (t, _color) in enumerate(clicks):
                if int(clock[0] // 5) > int(t // 5):
                    stake = amounts[i]
                    if outcomes[i] == 'win':
                        total += stake * (Decimal(str(targets[i])) - 1)
                    else:
                        total -= stake
            return float(total)

        engine._read_balance = balance

        class FakeGrabber:
            def grab(self, region):
                return 'result'

        class FakeReader:
            def read(self, area, **kwargs):
                index = int(clock[0] // 5)
                if clock[0] % 5 < 3:
                    return f'Bang @{seq[index + 5][0]:.2f}x', []
                return '2.00x', []

        def sleep(seconds):
            clock[0] += seconds
            if clock[0] > 180:
                raise AssertionError('engine failed to stop')

        with patch('cw.engine.Grabber', FakeGrabber), \
             patch('cw.engine.Reader', FakeReader), \
             patch('cw.engine.focus_game_window', return_value=True), \
             patch('cw.engine.time.monotonic', lambda: clock[0]), \
             patch('cw.engine.time.sleep', sleep):
            engine._run_batch()
        entries = [data for event, data in events if event == 'entry_click']
        self.assertEqual(len(entries), 10)
        self.assertEqual([d['number'] for d in entries], [1, 2, 3, 4, 5] * 2)
        self.assertEqual([d['target'] for d in entries],
                         [1.22, 1.48, 1.71, 1.22, 1.35] * 2)
        self.assertEqual([Decimal(d['stake']) for d in entries],
                         [Decimal(x) for x in ['0.5', '0.6', '0.7', '0.9', '1.1'] * 2])
        self.assertEqual(cashout_writes, [d['target'] for d in entries])
        self.assertEqual([data['outcome'] for event, data in events
                          if event == 'outcome_confirmed'], outcomes)
        self.assertEqual([data['rounds_observed'] for event, data in events
                          if event == 'batch_finished'], [5, 5])

    def test_remaining_rounds_counts_only_the_open_ladder(self):
        stakes = StakeProgression('2')
        self.assertEqual(stakes.remaining_rounds, 0)
        remaining = []
        for _ in range(6):
            stakes.settle('loss')
            remaining.append(stakes.remaining_rounds)
        self.assertEqual(remaining, [5, 4, 3, 2, 1, 0])

    def test_base_amount_and_wallet_parsers(self):
        self.assertEqual(parse_amount('0.00000001'), Decimal('.00000001'))
        self.assertIsNone(parse_amount('0'))
        self.assertIsNone(parse_amount('8 1.00'))

    def test_stake_read_back_tolerates_noise_and_trailing_zeros(self):
        # The tiny stake crop picks up neighbouring words; the number is still
        # the stake when it appears anywhere in the text.
        self.assertTrue(amount_matches('E Iivite 0.400000000', Decimal('0.4')))
        self.assertTrue(amount_matches('128', Decimal('128.000000000')))
        self.assertFalse(amount_matches('0.2', Decimal('0.4')))
        self.assertFalse(amount_matches('', Decimal('0.4')))
        self.assertFalse(amount_matches('0', Decimal('0')))
        self.assertTrue(amount_matches('N 0.500000/2', Decimal('0.5')))
        self.assertFalse(amount_matches('N 0.500000/2', Decimal('2')))
        self.assertFalse(amount_matches('5.000000 0.5', Decimal('0.5')))
        self.assertEqual(parse_amount('5.00000000 /2 D X'), Decimal('5.00000000'))
        self.assertTrue(amount_matches('5.00000000 /2 D X', Decimal('5')))
        self.assertEqual(parse_amount('5.00000000 1/2 x2'), Decimal('5.00000000'))
        self.assertIsNone(parse_amount('1/2'))

        self.assertEqual(parse_wallet('1 DOGE Wallet 9.1542246'), 9.1542246)
        self.assertEqual(parse_wallet('Wallet 10.682456'), 10.682456)
        self.assertIsNone(parse_wallet('1 DOGE Wallet'))
        # The badge crop catches a price or a multiplier beside the balance; a
        # whole read is not thrown away because of one stray number.
        self.assertEqual(parse_wallet('DOGE 120.199162 0.57'), 120.199162)
        self.assertEqual(parse_wallet('DOGE 96.9991624 15.2'), 96.9991624)

    def test_balance_delta_is_the_settled_outcome(self):
        self.assertEqual(Engine._settled_outcome(10.0, 10.096, .2, 1.48), 'win')
        self.assertEqual(Engine._settled_outcome(10.0, 9.8, .2, 1.48), 'loss')
        self.assertIsNone(Engine._settled_outcome(10.0, 10.0, .2, 1.48))
        self.assertIsNone(Engine._settled_outcome(10.0, 10.05, .2, 1.48))
        self.assertIsNone(Engine._settled_outcome(None, 10.0, .2, 1.48))

    def test_turnbal_color_win_does_not_depend_on_multiplier_target(self):
        # Color bets have their own payout odds; a positive settled balance
        # delta proves a win even when it differs from the multiplier target.
        self.assertEqual(Engine._turnbal_settled_outcome(100.0, 115.68, 16), 'win')
        self.assertEqual(Engine._turnbal_settled_outcome(100.0, 84.0, 16), 'loss')
        self.assertIsNone(Engine._turnbal_settled_outcome(100.0, 100.07, 8))

    def test_missing_wallet_region_returns_none(self):
        engine = Engine(new_store(), 'classic')
        engine.store.set('wallet_region', None)
        engine._record = lambda *_args, **_kwargs: None
        self.assertIsNone(engine._read_balance(object(), object()))

    def test_unreadable_wallet_does_not_block_the_entry(self):
        clock, clicks, events = [0.0], [], []
        engine = Engine(new_store(), 'turnbal')
        seq = [pair(1 + i * .13) for i in range(80)]
        engine._start_stakes = lambda *_: StakeProgression('8')
        engine._read_charts = lambda *_: seq[int(clock[0] // 5):int(clock[0] // 5) + 6]
        engine._set_amount = lambda *_: True
        engine._read_balance = lambda *_: None
        engine._record = lambda event, **data: events.append(event)
        def click(color, _):
            clicks.append(clock[0])
            engine.stop()
            return True
        engine._click = click
        class Grabber:
            def grab(self, region): return None
        class Reader:
            def read(self, area, **kwargs):
                return f'Bang @{seq[int(clock[0] // 5) + 5][0]:.2f}x', []
        def sleep(seconds):
            clock[0] += seconds
            if clock[0] > 200:
                raise AssertionError('entry never happened')
        with patch('cw.engine.Grabber', Grabber), patch('cw.engine.Reader', Reader), \
             patch('cw.engine.focus_game_window', return_value=True), \
             patch('cw.engine.time.monotonic', lambda: clock[0]), \
             patch('cw.engine.time.sleep', sleep):
            engine._run_batch()
        self.assertEqual(len(clicks), 1)
        self.assertIn('balance_unavailable', events)
        self.assertIn('entry_click', events)

    def test_entry_click_survives_the_bang_screen_disappearing(self):
        clock, clicks, events = [0.0], [], []
        engine = Engine(new_store(), 'turnbal')
        seq = [pair(1 + i * .13) for i in range(20)]
        engine._start_stakes = lambda *_: StakeProgression('8')
        engine._read_charts = lambda *_: seq[:10]
        engine._set_amount = lambda *_: True
        engine._read_balance = lambda *_: 100.0
        engine._record = lambda event, **data: events.append(event)
        seen = {'bang': False}
        def click(color, _):
            clicks.append(clock[0])
            engine.stop()
            return True
        engine._click = click
        class Grabber:
            def grab(self, region): return None
        class Reader:
            def read(self, area, **kwargs):
                if clock[0] > 3 and not seen['bang']:
                    seen['bang'] = True
                    return 'Bang @2.56x', []
                return 'Starts in 5.2 s', []
        def sleep(seconds):
            clock[0] += seconds
            if clock[0] > 60:
                raise AssertionError('entry never happened')
        with patch('cw.engine.Grabber', Grabber), patch('cw.engine.Reader', Reader), \
             patch('cw.engine.focus_game_window', return_value=True), \
             patch('cw.engine.time.monotonic', lambda: clock[0]), \
             patch('cw.engine.time.sleep', sleep):
            engine._run_batch()
        self.assertEqual(len(clicks), 1)
        self.assertIn('entry_click', events)

    def test_real_screen_pixels_drive_the_settled_outcome(self):
        """A live grab returns an ndarray; no truthiness test may touch it."""
        clock, clicks, events = [0.0], [], []
        engine = Engine(new_store(), 'turnbal')
        stakes = StakeProgression('8', max_doublings=4)
        stakes.settle('loss')
        # سقف هدف (کوچک‌ترین چهارم) نباید این تست را به هدف دیگری ببرد.
        seq = [pair(2.4 + i*.13) for i in range(80)]
        engine._start_stakes = lambda *_: stakes
        engine._read_charts = lambda *_: seq[int(clock[0]//5):int(clock[0]//5)+6]
        engine._set_amount = lambda *_: True
        engine._read_balance = lambda *_: 115.68 if clicks else 100.0
        engine._click = lambda *_: clicks.append(clock[0]) or True

        def record(event, **data):
            events.append((event, data))
            if event == 'outcome_confirmed':
                engine.stop()

        engine._record = record

        class Grabber:
            def grab(self, region):
                return np.zeros((70, 260, 3), dtype=np.uint8)

        class Reader:
            def read(self, area, **kwargs):
                return 'Bang @2.00x', []

        def sleep(seconds):
            clock[0] += seconds
            if clock[0] > 120:
                raise AssertionError('outcome was never confirmed')

        with patch('cw.engine.Grabber', Grabber), patch('cw.engine.Reader', Reader), \
             patch('cw.engine.focus_game_window', return_value=True), \
             patch('cw.engine.time.monotonic', lambda: clock[0]), \
             patch('cw.engine.time.sleep', sleep):
            engine._run_batch()
        settled = [data for event, data in events if event == 'outcome_confirmed']
        self.assertEqual(len(settled), 1)
        self.assertEqual(settled[0]['outcome'], 'win')
        self.assertEqual(settled[0]['next_stake'], '8')
        self.assertEqual(stakes.amount, Decimal(8))

    def test_classic_fixed_start_and_single_recovery(self):
        for result in ('win', 'loss'):
            stakes = StakeProgression('1', risk_level='VERY LOW')
            self.assertEqual((stakes.amount, stakes.cashout_target), (1, 1.25))
            self.assertEqual(stakes.settle('loss'), 4)
            self.assertEqual(stakes.cashout_target, 1.30)
            self.assertEqual(stakes.settle(result), 1)
            self.assertEqual(stakes.cashout_target, 1.25)
            self.assertEqual(stakes.settle('win'), 1)
            self.assertEqual(stakes.cashout_target, 1.25)

    def test_classic_custom_ladder_cycles_after_last_stage_regardless_of_result(self):
        targets = [1.25, 1.30, 1.35, 1.40]
        for final_result in ('win', 'loss'):
            stakes = StakeProgression(
                '3', risk_level='VERY LOW', mode='classic',
                cashout_targets=targets, recovery_stakes=['6', '8'])
            self.assertEqual((stakes.amount, stakes.cashout_target), (3, 1.25))
            self.assertEqual((stakes.settle('loss'), stakes.cashout_target), (6, 1.30))
            self.assertEqual((stakes.settle('loss'), stakes.cashout_target), (8, 1.35))
            self.assertEqual((stakes.settle(final_result), stakes.cashout_target), (3, 1.25))
            self.assertEqual((stakes.settle('win'), stakes.cashout_target), (6, 1.30))

    def test_classic_custom_ladder_win_still_advances_the_fixed_program(self):
        stakes = StakeProgression(
            '3', risk_level='VERY LOW', mode='classic',
            cashout_targets=['1.25', '1.30', '1.40', '1.50'],
            recovery_stakes=['6', '8'])
        self.assertEqual((stakes.settle('loss'), stakes.cashout_target), (6, 1.30))
        self.assertEqual((stakes.settle('win'), stakes.cashout_target), (8, 1.40))
        self.assertEqual((stakes.settle('win'), stakes.cashout_target), (3, 1.25))

    def test_custom_ladder_supports_third_recovery_and_fourth_stage(self):
        stakes = StakeProgression(
            '3', risk_level='VERY LOW', mode='classic',
            cashout_targets=[1.25, 1.30, 1.40, 1.60],
            recovery_stakes=['6', '8', '10'])
        amounts = [stakes.settle('loss') for _ in range(4)]
        self.assertEqual(amounts, [6, 8, 10, 3])
        self.assertEqual(stakes.cashout_target, 1.25)

    def test_classic_five_stage_fixed_cycle_uses_targets_and_stakes_in_order(self):
        targets = [1.22, 1.48, 1.71, 1.22, 1.35]
        for outcome in ('win', 'loss'):
            stakes = StakeProgression(
                '0.5', risk_level='VERY LOW', mode='classic',
                cashout_targets=targets,
                recovery_stakes=['0.6', '0.7', '0.9', '1.1'])
            seen = []
            for _ in range(5):
                seen.append((stakes.amount, stakes.cashout_target))
                stakes.settle(outcome)
            self.assertEqual(seen, [
                (Decimal('0.5'), 1.22),
                (Decimal('0.6'), 1.48),
                (Decimal('0.7'), 1.71),
                (Decimal('0.9'), 1.22),
                (Decimal('1.1'), 1.35),
            ])
            self.assertEqual((stakes.amount, stakes.cashout_target), (Decimal('0.5'), 1.22))

    def test_single_recovery(self):
        for result in ('win', 'loss'):
            for base, recovery in [('3', '10'), ('0.5', '1.67'), ('0.00000001', '0.00000004')]:
                stakes = StakeProgression(base, risk_level='VERY LOW', mode='turnbal')
                self.assertEqual(stakes.settle('loss'), Decimal(recovery))
                self.assertEqual(stakes.prepare_color('yellow'), Decimal(recovery))
                self.assertEqual(stakes.cashout_target, 1.30)
                self.assertEqual(stakes.remaining_rounds, 1)
                self.assertEqual(stakes.settle(result), Decimal(base))
                self.assertEqual(stakes.cashout_target, 1.40)

    def test_sixth_loss_resets_the_stake_after_five_doubles(self):
        stakes = StakeProgression('2')
        self.assertEqual(stakes.amount, Decimal(2))
        amounts = [stakes.settle('loss') for _ in range(9)]
        self.assertEqual(amounts, [4, 8, 16, 32, 64, 2, 4, 8, 16])
        self.assertEqual(stakes.settle('win'), Decimal(2))

    def test_turnbal_allows_four_doublings_for_non_yellow(self):
        stakes = StakeProgression('2', max_doublings=4)
        amounts = [stakes.settle('loss') for _ in range(5)]
        self.assertEqual(amounts, [4, 8, 16, 32, 2])

    def test_a_win_on_any_rung_returns_to_base_stake_and_first_cashout(self):
        for depth in range(6):
            with self.subTest(depth=depth):
                stakes = StakeProgression('2', risk_level='LOW')
                for _ in range(depth):
                    stakes.settle('loss')
                self.assertEqual(stakes.cashout_target,
                                 (1.60, 1.50, 1.40, 1.30, 1.35, 1.25)[depth])
                self.assertEqual(stakes.settle('win'), Decimal(2))
                self.assertEqual(stakes.losses, 0)
                self.assertEqual(stakes.amount, Decimal(2))
                self.assertEqual(stakes.cashout_target, 1.60)
                self.assertEqual(stakes.settle('loss'), Decimal(4))
                self.assertEqual(stakes.cashout_target, 1.50)

    def test_yellow_next_bet_resets_to_base_without_affecting_other_colors(self):
        stakes = StakeProgression('2', max_doublings=4)
        stakes.settle('loss')
        stakes.settle('loss')
        self.assertEqual(stakes.prepare_color('green'), Decimal(8))
        self.assertEqual(stakes.prepare_color('yellow'), Decimal(2))
        self.assertEqual(stakes.losses, 0)
        self.assertEqual(stakes.settle('loss'), Decimal(4))

    def test_unknown_outcome_does_not_change_stake(self):
        stake = StakeProgression('8')
        stake.settle('loss')
        stake.settle('loss')
        self.assertEqual(stake.amount, Decimal(32))
        with self.assertRaises(ValueError):
            stake.settle('unknown')
        self.assertEqual(stake.amount, Decimal(32))
        stake.settle('win')
        self.assertEqual(stake.amount, Decimal(8))

    def test_restart_counts_only_fresh_observations(self):
        batch = Batch()
        seq = [pair(1 + i*.13) for i in range(25)]
        batch.observe(seq[:6])
        batch.observe(seq[4:10])
        batch.prepare('turnbal', lambda _: False, 1.9)
        batch.restart()
        batch.observe(seq[4:10])
        self.assertEqual(batch.samples, [])
        batch.observe(seq[5:11])
        self.assertEqual(batch.samples, seq[10:11])

    def test_ambiguous_turnbal_wallet_delta_stops_without_an_extra_click(self):
        clock, clicks, events = [0.0], [], []
        seq = [pair(1 + i*.13) for i in range(100)]
        engine = Engine(new_store(), 'turnbal')
        stakes = StakeProgression('8')
        for _ in range(3):
            stakes.settle('loss')
        stake_at_click = []
        engine._start_stakes = lambda *_: stakes
        engine._read_charts = lambda *_: seq[int(clock[0]//5):int(clock[0]//5)+6]
        def click(*_):
            clicks.append(clock[0])
            stake_at_click.append(stakes.amount)
            return True
        engine._click = click
        engine._set_amount = lambda *_: True
        # An ambiguous delta cannot prove an outcome, even at the cap.
        engine._read_balance = lambda *_: 100.07 if clicks else 100.0

        def record(event, **data):
            events.append(event)
            if event == 'round_unknown':
                engine.stop()

        engine._record = record

        class Grabber:
            def grab(self, region): return None

        class Reader:
            def read(self, area, **kwargs):
                i = int(clock[0]//5)
                return f'Bang @{seq[i+5][0]:.2f}x', []

        def sleep(seconds):
            clock[0] += seconds
            if clock[0] > 120:
                raise AssertionError('unknown outcome was never recovered')

        with patch('cw.engine.Grabber', Grabber), patch('cw.engine.Reader', Reader), \
             patch('cw.engine.focus_game_window', return_value=True), \
             patch('cw.engine.time.monotonic', lambda: clock[0]), patch('cw.engine.time.sleep', sleep):
            engine._run_batch()
        self.assertIn('round_unknown', events)
        self.assertNotIn('outcome_confirmed', events)
        self.assertEqual(len(clicks), 1)
        self.assertEqual(stakes.amount, stake_at_click[0])

    def test_bet_the_site_never_took_is_clicked_again(self):
        """A round ended with the wallet untouched: the bet never existed."""
        clock, clicks, events = [0.0], [], []
        seq = [pair(1 + i*.13) for i in range(100)]
        engine = Engine(new_store(), 'turnbal')
        engine._start_stakes = lambda *_: StakeProgression('8')
        engine._read_charts = lambda *_: seq[int(clock[0]//5):int(clock[0]//5)+6]
        engine._set_amount = lambda *_: True
        engine._read_balance = lambda *_: 100.0
        engine.store.set('bet_points.green', [513, 700])
        engine.store.set('bet_point_monitor', 1)

        def click(color, _):
            clicks.append(clock[0])
            if len(clicks) == 2:
                engine.stop()
            return True

        engine._click = click
        engine._record = lambda event, **data: events.append(event)

        class Grabber:
            def grab(self, region):
                if not region:
                    return None
                if int(region.get('width', 0)) == 180:
                    return np.zeros((48, 180, 3), dtype=np.uint8)
                return np.zeros((70, 260, 3), dtype=np.uint8)

        class Reader:
            def read(self, area, **kwargs):
                # The button crop is enlarged; the result crop is read as is.
                if area.shape[1] == 360:
                    return 'Bet (Next round)', []
                return 'Bang @2.00x', []

        def sleep(seconds):
            clock[0] += seconds
            if clock[0] > 120:
                raise AssertionError('a bet that never existed was waited for')

        with patch('cw.engine.Grabber', Grabber), patch('cw.engine.Reader', Reader), \
             patch('cw.engine.focus_game_window', return_value=True), \
             patch('cw.engine.time.monotonic', lambda: clock[0]), patch('cw.engine.time.sleep', sleep):
            engine._run_batch()
        self.assertIn('bet_missing', events)
        self.assertIn('entry_click', events)
        self.assertEqual(len(clicks), 2)
        self.assertNotIn('outcome_confirmed', events)


if __name__ == '__main__':
    unittest.main()
