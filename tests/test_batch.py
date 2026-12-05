import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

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
        self.assertEqual(len(batch.plan), 5)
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
                engine._read_charts = lambda *_: seq[int(clock[0] // 5):int(clock[0] // 5) + 6]
                engine._click = lambda color, _: clicks.append((clock[0], color)) or True
                def record(event, **data):
                    events.append((event, data))
                    if event == 'batch_finished' and data['cycle'] == 2:
                        engine.stop()
                engine._record = record
                engine._start_stakes = lambda *_: StakeProgression('0.00000001')
                engine._set_cashout = lambda *_: True
                engine._set_amount = lambda amount, *_: amounts.append(amount) or True
                outcomes = ['loss', 'loss', 'win', 'loss', 'win'] * 2
                def counts(*_):
                    completed = [i for i, (t, _) in enumerate(clicks)
                                 if int(clock[0] // 5) > int(t // 5)]
                    return (sum(outcomes[i] == 'win' for i in completed),
                            sum(outcomes[i] == 'loss' for i in completed))
                engine._read_counts = counts
                class FakeGrabber:
                    def grab(self, region): return 'result'
                class FakeReader:
                    def read(self, area):
                        index = int(clock[0] // 5)
                        if clock[0] % 5 < 3:
                            return f'Bang @{seq[index + 5][0]:.2f}x', []
                        return '2.00x', []
                def sleep(seconds):
                    clock[0] += seconds
                    if clock[0] > 180:
                        raise AssertionError('engine failed to stop')
                with patch('cw.engine.Grabber', FakeGrabber), patch('cw.engine.Reader', FakeReader), \
                     patch('cw.engine.time.monotonic', lambda: clock[0]), patch('cw.engine.time.sleep', sleep):
                    engine._run_batch()
                entries = [data for event, data in events if event == 'entry_click']
                settled = [data for event, data in events if event == 'outcome_confirmed']
                self.assertEqual(len(entries), 10)
                self.assertEqual([d['cycle'] for d in entries], [1]*5 + [2]*5)
                self.assertEqual([d['number'] for d in entries], [1,2,3,4,5]*2)
                self.assertEqual([Decimal(d['stake']) for d in entries[:5]],
                                 list(map(Decimal,['.00000001','.00000002','.00000004','.00000001','.00000002'])))
                self.assertEqual([d['outcome'] for d in settled], outcomes)
                self.assertEqual(int(clicks[5][0]//5) - int(clicks[4][0]//5), 11)
                self.assertEqual(len(clicks), 10)

    def test_base_amount_precision_and_counter_parser(self):
        self.assertEqual(parse_amount('0.00000001'), Decimal('.00000001'))
        self.assertIsNone(parse_amount('0'))
        self.assertIsNone(parse_amount('8 1.00'))
        self.assertEqual(parse_bet_counts('Win 0 Lose 0'), (0,0))
        self.assertEqual(parse_bet_counts('Win 10 Lose 12'), (10,12))
        self.assertIsNone(parse_bet_counts('Win 10'))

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
                def read(self, area):
                    i = int(clock[0]//5)
                    return f'Bang @{seq[i+5][0]:.2f}x', []
            def sleep(seconds):
                clock[0] += seconds
                if clock[0] > 220:
                    raise AssertionError('timeout did not stop')
            with patch('cw.engine.Grabber', Grabber), patch('cw.engine.Reader', Reader), \
                 patch('cw.engine.time.monotonic', lambda: clock[0]), patch('cw.engine.time.sleep', sleep):
                with self.assertRaises(ValueError):
                    # Ambiguous counters raise immediately. Unconfirmed counters
                    # fail at the next result rather than enter another round.
                    engine._run_batch()
            self.assertEqual(len(clicks), 1)
            self.assertEqual(stakes.amount, Decimal(8))
            self.assertNotIn('outcome_confirmed', events)


if __name__ == '__main__':
    unittest.main()
