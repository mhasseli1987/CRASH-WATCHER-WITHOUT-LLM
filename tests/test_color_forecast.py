import unittest
from pathlib import Path
from unittest.mock import patch

from cw.color_forecast import ColorForecaster, parse_color_predictions, reduce_yellow_risk
from cw.engine import Engine
from cw.rules import evaluate
from cw.settings import Store


def store():
    return Store(Path(__file__).parent / "unused-test-settings.json")


class ColorForecastTests(unittest.TestCase):
    def test_turnbal_yellow_rule_requires_twelve_observations(self):
        only_yellow = lambda rule: rule == "yellow"
        self.assertIsNone(evaluate("turnbal", [(1.2, "red")] * 11,
                                   only_yellow, 1.9))
        self.assertEqual(evaluate("turnbal", [(1.2, "red")] * 12,
                                  only_yellow, 1.9).color, "yellow")

    def test_yellow_is_replaced_unless_ai_repeats_it_and_is_capped(self):
        self.assertEqual(
            reduce_yellow_risk(["yellow", "red", "green", "yellow", "yellow", "green"]),
            ["green", "red", "green", "green", "green", "green"],
        )
        self.assertEqual(
            reduce_yellow_risk(["yellow", "yellow", "yellow", "green", "red", "yellow"]),
            ["yellow", "green", "green", "green", "red", "green"],
        )

    def test_parser_accepts_only_six_supported_colors(self):
        self.assertEqual(
            parse_color_predictions('{"predictions":["red","green","yellow","red","green","yellow"]}'),
            ["red", "green", "yellow", "red", "green", "yellow"],
        )
        self.assertIsNone(parse_color_predictions('{"predictions":["red","blue"]}'))
        self.assertIsNone(parse_color_predictions('{"predictions":["red","green"]}'))
        self.assertIsNone(parse_color_predictions(""))

    def test_forecaster_returns_color_strings_and_dedupes(self):
        settings = store()
        colors = ["red", "green", "yellow"] * 3
        forecaster = ColorForecaster(settings)
        self.assertTrue(forecaster.enabled)
        answer = '{"predictions":["green","red","yellow","green","red","yellow"]}'
        with patch("cw.color_forecast.ask_ollama_colors", return_value=answer):
            self.assertTrue(forecaster.request(colors))
            forecaster._thread.join(5)
        self.assertEqual(forecaster.result(colors), ["green", "red", "yellow", "green", "red", "yellow"])
        self.assertFalse(forecaster.request(colors))

    def test_classic_engine_has_no_color_forecaster(self):
        self.assertIsNone(Engine(store(), "classic").color_forecaster)
        self.assertIsNotNone(Engine(store(), "turnbal").color_forecaster)


if __name__ == "__main__":
    unittest.main()
