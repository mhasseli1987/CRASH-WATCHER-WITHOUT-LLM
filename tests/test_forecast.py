import unittest
from pathlib import Path
from unittest.mock import patch

from cw.engine import Engine
from cw.forecast import Forecaster, parse_predictions
from cw.settings import Store
from cw.stakes import StakeProgression


def new_store():
    return Store(Path(__file__).parent / "unused-test-settings.json")


def pair(v):
    return (v, "red" if v < 2 else "green")


class ParseTests(unittest.TestCase):
    def test_predictions_from_json_and_prose(self):
        self.assertEqual(
            parse_predictions('{"predictions": [1.2, 3.4, 12, 1.05, 2]}'),
            [1.2, 3.4, 12.0, 1.05, 2.0],
        )
        self.assertEqual(
            parse_predictions("بعدی: 1.30, 2.10 و 9.5 و 11 و 1.8"),
            [1.3, 2.1, 9.5, 11.0, 1.8],
        )
        self.assertEqual(parse_predictions("[1.5, 2.5]"), [1.5, 2.5])
        self.assertIsNone(parse_predictions(""))
        self.assertIsNone(parse_predictions('{"predictions": []}'))
        self.assertIsNone(parse_predictions('{"predictions": [0.2, -4]}'))

    def test_forecaster_is_off_by_default_and_dedupes(self):
        store = new_store()
        forecaster = Forecaster(store)
        self.assertFalse(forecaster.enabled)
        self.assertFalse(forecaster.request([1.1, 1.2, 1.3]))
        store.set("forecast.enabled", True)
        with patch("cw.forecast.ask_ollama", side_effect=RuntimeError("no server")):
            self.assertTrue(forecaster.request([1.1, 1.2, 1.3]))
            forecaster._thread.join(5)
            self.assertFalse(forecaster.request([1.1, 1.2, 1.3]))
            self.assertEqual(forecaster.failure([1.1, 1.2, 1.3]), "no server")
            self.assertIsNone(forecaster.result([1.1, 1.2, 1.3]))

    def test_echoed_history_is_not_accepted_as_a_prediction(self):
        store = new_store()
        store.set("forecast.enabled", True)
        forecaster = Forecaster(store)
        values = [1.1, 1.2, 1.3, 1.4, 1.5]
        echoed = '{"predictions": [1.1, 1.2, 1.3, 1.4, 1.5]}'
        with patch("cw.forecast.ask_ollama", return_value=echoed):
            self.assertTrue(forecaster.request(values))
            forecaster._thread.join(5)
        self.assertIsNone(forecaster.result(values))
        self.assertIn("تاریخچه", forecaster.failure(values))


def run_engine(engine, reader_text, clicks, events, limit=60, click=None):
    clock = [0.0]

    def default_click(color, _grabber):
        clicks.append((clock[0], color))
        engine.stop()
        return True

    engine._click = click or default_click
    engine._set_cashout = lambda *_: True

    class Grabber:
        def grab(self, region):
            return None

    class Reader:
        def read(self, area, **kwargs):
            return reader_text, []

    def sleep(seconds):
        clock[0] += seconds
        if clock[0] > limit:
            raise AssertionError("entry never happened")

    engine._record = lambda event, **data: events.append((event, data))
    with patch("cw.engine.Grabber", Grabber), patch("cw.engine.Reader", Reader), \
         patch("cw.engine.focus_game_window", return_value=True), \
         patch("cw.engine.time.monotonic", lambda: clock[0]), \
         patch("cw.engine.time.sleep", sleep):
        engine._run_batch()


class StubForecast:
    enabled = True

    def __init__(self, predictions=None, failure=None):
        self.predictions = predictions
        self.error = failure

    def request(self, values):
        return True

    def result(self, values):
        return self.predictions

    def ready_at(self, values):
        return 0.0

    def failure(self, values):
        return self.error


class EarlyClickTests(unittest.TestCase):
    def prepare(self, engine):
        seq = [pair(1 + i * .13) for i in range(60)]
        engine._start_stakes = lambda *_: StakeProgression("8")
        engine._read_charts = lambda *_: seq[:10]
        engine._set_amount = lambda *_: True
        engine._read_balance = lambda *_: 100.0

    def test_forecast_clicks_without_waiting_for_bang_screen(self):
        engine = Engine(new_store(), "turnbal")
        self.prepare(engine)
        engine.forecaster = StubForecast([1.2, 1.3, 1.15, 2.5, 1.05])
        clicks, events = [], []
        run_engine(engine, "Starts in 5.2 s", clicks, events)
        self.assertEqual(len(clicks), 1)
        # Ten samples are insufficient for the 12-round yellow rule, so the
        # safe non-yellow fallback is selected; multiplier predictions only
        # decide when the click is sent.
        self.assertEqual(clicks[0][1], "red")
        entries = [data for event, data in events if event == "entry_click"]
        self.assertEqual(entries[0]["source"], "forecast")
        self.assertEqual(entries[0]["predictions"], [1.2, 1.3, 1.15, 2.5, 1.05])

    def test_rule_sets_colour_while_forecast_only_times_the_click(self):
        engine = Engine(new_store(), "turnbal")
        engine._start_stakes = lambda *_: StakeProgression("8")
        # Cycle rule: a yellow just before the newest result means green.
        seq = [pair(1.0)] * 7 + [(5.0, "green"), (12.0, "yellow"), (1.5, "red")]
        engine._read_charts = lambda *_: seq
        engine._set_amount = lambda *_: True
        engine._read_balance = lambda *_: 100.0
        # Every predicted value is below 2.0, i.e. red if the model decided.
        engine.forecaster = StubForecast([1.2, 1.2, 1.19, 1.21, 1.18])
        clicks, events = [], []
        run_engine(engine, "Starts in 5.2 s", clicks, events)
        self.assertEqual(len(clicks), 1)
        self.assertEqual(clicks[0][1], "green")
        entry = [data for event, data in events if event == "entry_click"][0]
        self.assertEqual(entry["color"], "green")
        self.assertEqual(entry["predictions"], [1.2, 1.2, 1.19, 1.21, 1.18])

    def test_click_is_not_delayed_by_stake_or_balance_work(self):
        engine = Engine(new_store(), "turnbal")
        self.prepare(engine)
        engine.forecaster = StubForecast([1.2, 1.3, 1.15, 2.5, 1.05])
        order = []

        def amount(*_args):
            order.append("amount")
            return True

        def balance(*_args):
            order.append("balance")
            return 100.0

        def click(_color, _grabber):
            order.append("click")
            engine.stop()
            return True

        engine._set_amount = amount
        engine._read_balance = balance
        clicks, events = [], []
        run_engine(engine, "Starts in 5.2 s", clicks, events, click=click)
        self.assertIn("click", order)
        self.assertIn("balance", order)
        # Stake/cash-out inputs are prepared before the answer arrives; the
        # balance is read just before the click because the site deducts the
        # stake with the bet.
        self.assertLess(order.index("amount"), order.index("balance"))
        self.assertLess(order.index("balance"), order.index("click"))

    def test_balance_is_cached_for_the_next_entry(self):
        engine = Engine(new_store(), "classic")
        reads = []
        engine._read_balance = lambda *_: reads.append(1) or 12.5

        class Grabber:
            def grab(self, region):
                return None

        class Reader:
            def read(self, area, **kwargs):
                return "", []

        self.assertEqual(engine._balance_before_bet(Grabber(), Reader()), 12.5)
        engine._balance = 12.5
        self.assertEqual(engine._balance_before_bet(Grabber(), Reader()), 12.5)
        self.assertEqual(len(reads), 1)

    def test_failed_forecast_falls_back_to_bang_detection(self):
        engine = Engine(new_store(), "turnbal")
        self.prepare(engine)
        engine.forecaster = StubForecast(None, "connection refused")
        clicks, events = [], []
        run_engine(engine, "Bang @2.56x", clicks, events)
        self.assertEqual(len(clicks), 1)
        self.assertIn("forecast_failed", [event for event, _ in events])
        entries = [data for event, data in events if event == "entry_click"]
        self.assertNotIn("source", entries[0])


if __name__ == "__main__":
    unittest.main()
