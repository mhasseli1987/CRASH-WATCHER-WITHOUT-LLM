import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch
import numpy as np

from cw.batch import Batch
from cw.engine import Engine
from cw.settings import Store
from cw.stakes import StakeProgression
from cw.ocr import parse_amount, parse_bet_counts

def new_store():
    return Store(Path(__file__).parent / "unused-test-settings.json")


def pair(v):
    return (v, 'red' if v < 2 else 'green')


class BatchTests(unittest.TestCase):
    def test_requires_ten_and_target_uses_baseline(self):
        batch = Batch()
        batch.observe([pair(1.2 + i * .1) for i in range(6)])
        batch.prepare('classic', lambda _: False, 1.9)
        self.assertEqual(batch.plan, ())
        batch.observe([pair(1.2 + i * .1) for i in range(4, 10)])
        batch.prepare('classic', lambda _: False, 1.9)
        self.assertAlmostEqual(batch.next.target, 1.5)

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
        with patch('cw.engine.set_numeric_value') as set_value:
            self.assertFalse(engine._set_cashout(1.9, Fake(), Fake()))
            set_value.assert_called_once()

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
                engine = Engine(store, mode)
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
                engine._set_cashout = lambda *_: True
                engine._set_amount = lambda amount, *_: amounts.append(amount) or True
                outcomes = ['loss', 'loss', 'win', 'loss', 'win', 'win'] * 2
                def counts(*_):
                    completed = [i for i, (t, _) in enumerate(clicks)
                                 if int(clock[0] // 5) > int(t // 5)]
                    return (sum(outcomes[i] == 'win' for i in completed),
                            sum(outcomes[i] == 'loss' for i in completed))
                engine._read_counts = counts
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
                self.assertEqual([Decimal(d['stake']) for d in entries[:5]],
                                 list(map(Decimal,['.00000001','.00000002','.00000004','.00000001','.00000002'])))
                self.assertEqual([d['outcome'] for d in settled], outcomes)
                self.assertEqual(int(clicks[6][0]//5) - int(clicks[5][0]//5), 11)
                self.assertEqual(len(clicks), 12)

    def test_base_amount_precision_and_counter_parser(self):
        self.assertEqual(parse_amount('0.00000001'), Decimal('.00000001'))
        self.assertIsNone(parse_amount('0'))
        self.assertIsNone(parse_amount('8 1.00'))
        self.assertEqual(parse_bet_counts('Win 0 Lose 0'), (0,0))
        self.assertEqual(parse_bet_counts('Win 10 Lose 12'), (10,12))
        self.assertIsNone(parse_bet_counts('Win 10'))

    def test_live_stats_retries_unthresholded_crop(self):
        engine = Engine(new_store(), 'classic')
        engine.store.set('mode_regions.classic.bet_stats_region',
                         {'monitor': 1, 'x': 906, 'y': 785, 'width': 300, 'height': 55})
        engine._record = lambda *_args, **_kwargs: None
        class FakeGrabber:
            def grab(self, region):
                self.region = region
                return np.full((55, 300, 3), 80, dtype=np.uint8)
        class FakeReader:
            def __init__(self): self.calls = 0
            def read(self, area):
                self.calls += 1
                return ('Win 0' if self.calls == 1 else 'Win 0 Lose 0'), []
        grabber, reader = FakeGrabber(), FakeReader()
        self.assertEqual(engine._read_counts(grabber, reader), (0, 0))
        self.assertEqual(reader.calls, 2)
        self.assertEqual(grabber.region['y'], 785)

    def test_missing_live_stats_region_returns_none(self):
        engine = Engine(new_store(), 'classic')
        engine._record = lambda *_args, **_kwargs: None
        self.assertIsNone(engine._read_counts(object(), object()))

    def test_unreadable_live_stats_does_not_block_the_entry(self):
        clock, clicks, events = [0.0], [], []
        engine = Engine(new_store(), 'turnbal')
        seq = [pair(1 + i * .13) for i in range(80)]
        engine._start_stakes = lambda *_: StakeProgression('8')
        engine._read_charts = lambda *_: seq[int(clock[0] // 5):int(clock[0] // 5) + 6]
        engine._set_amount = lambda *_: True
        engine._read_counts = lambda *_: None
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
        self.assertIn('counts_unavailable', events)
        self.assertIn('entry_click', events)

    def test_entry_click_survives_the_bang_screen_disappearing(self):
        clock, clicks, events = [0.0], [], []
        engine = Engine(new_store(), 'turnbal')
        seq = [pair(1 + i * .13) for i in range(20)]
        engine._start_stakes = lambda *_: StakeProgression('8')
        engine._read_charts = lambda *_: seq[:10]
        engine._set_amount = lambda *_: True
        engine._read_counts = lambda *_: (0, 0)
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

    def test_unconfirmed_or_ambiguous_bet_never_doubles_or_reenters(self):
        for ambiguous in (False, True):
            clock, clicks, events = [0.0], [], []
            seq = [pair(1 + i*.13) for i in range(100)]
            engine = Engine(new_store(), 'turnbal')
            stakes = StakeProgression('8')
            engine._start_stakes = lambda *_: stakes
            engine._read_charts = lambda *_: seq[int(clock[0]//5):int(clock[0]//5)+6]
            engine._click = lambda *_: clicks.append(clock[0]) or True
            engine._set_amount = lambda *_: True
            engine._read_counts = lambda *_: (2,0) if ambiguous and clicks else (0,0)
            engine._record = lambda event, **data: events.append(event)
            class Grabber:
                def grab(self, region): return None
            class Reader:
                def read(self, area, **kwargs):
                    i = int(clock[0]//5)
                    return f'Bang @{seq[i+5][0]:.2f}x', []
            def sleep(seconds):
                clock[0] += seconds
                if clock[0] > 220:
                    raise AssertionError('timeout did not stop')
            with patch('cw.engine.Grabber', Grabber), patch('cw.engine.Reader', Reader), \
                 patch('cw.engine.focus_game_window', return_value=True), \
                 patch('cw.engine.time.monotonic', lambda: clock[0]), patch('cw.engine.time.sleep', sleep):
                if ambiguous:
                    with self.assertRaises(ValueError):
                        engine._run_batch()
                else:
                    engine._run_batch()
                    self.assertIn('round_timeout', events)
            self.assertEqual(len(clicks), 1)
            self.assertEqual(stakes.amount, Decimal(8))
            self.assertNotIn('outcome_confirmed', events)


if __name__ == '__main__':
    unittest.main()
