"""قانون‌های ترن‌بال و کلاسیک، به همان ترتیبی که در پنجره دیده می‌شوند."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Rule:
    key: str
    title: str
    hint: str


@dataclass(frozen=True)
class Decision:
    title: str
    color: str      # red | green | yellow
    target: float   # هدف کش‌اوت


TURNBAL = (
    Rule("red", "سیگنال قرمز", "۳ سبزِ پشت‌هم ← قرمز"),
    Rule("green", "سیگنال سبز", "بعد از زرد ← سبز"),
    Rule("yellow", "سیگنال زرد", "۱۲ دور بی‌زرد ← زرد"),
    Rule("pair_flip", "پیرو جفت", "دو رنگ یکسان ← رنگ مخالف"),
    Rule("cashout", "کش‌اوت خودکار", "۱٫۹۰ ← ۱٫۷۰ ← ۱٫۶۰ ← ۱٫۴۰ با باخت پیاپی"),
)

CLASSIC = (
    Rule("pair_flip", "پیرو جفت", "دو رنگ یکسان ← رنگ مخالف"),
    Rule("row_signal", "سیگنال ردیف", "۴ ردیفِ هم‌رنگ ← رنگ مخالف"),
    Rule("streak_signal", "سیگنال استریک", "استریک ۶تایی ← همان رنگ"),
    Rule("value_bet", "شرط ارزشی", "۱٫۰۰ / ۱٫۱۱ / ۱٫۹۹ ← سبز · ۲٫۰۸ ← زرد"),
    Rule("cashout", "کش‌اوت خودکار", "۱٫۹۰ ← ۱٫۷۰ ← ۱٫۶۰ ← ۱٫۴۰ با باخت پیاپی"),
)

RULES = {"turnbal": TURNBAL, "classic": CLASSIC}

OPPOSITE = {"red": "green", "green": "red", "yellow": "green"}
VALUE_BETS = ((1.00, "green"), (1.11, "green"), (1.99, "green"), (2.08, "yellow"))


def classify(value: float, red_thr: float = 2.0, yellow_thr: float = 10.0) -> str:
    if value < red_thr:
        return "red"
    if value >= yellow_thr:
        return "yellow"
    return "green"


def _streak(colors):
    if not colors:
        return None, 0
    color = colors[-1]
    length = 0
    for item in reversed(colors):
        if item != color:
            break
        length += 1
    return color, length


def evaluate(mode: str, seq, enabled, target: float):
    """اولین قانونِ روشن که شرطش برقرار است برنده است (به ترتیب)."""
    colors = [color for _, color in seq]
    if not colors:
        return None
    if mode == "classic":
        return _classic(colors, seq, enabled, target)
    return _turnbal(colors, enabled, target)


def _turnbal(colors, enabled, target):
    color, streak = _streak(colors)
    if enabled("red") and len(colors) >= 3 and colors[-3:] == ["green", "green", "green"]:
        return Decision("سیگنال قرمز", "red", target)
    if enabled("green") and len(colors) >= 2 and colors[-2] == "yellow":
        return Decision("سیگنال سبز", "green", target)
    # Yellow is the riskiest option in Trend Ball; wait for a longer absence.
    if enabled("yellow") and len(colors) >= 12 and "yellow" not in colors[-12:]:
        return Decision("سیگنال زرد", "yellow", target)
    if enabled("pair_flip") and streak == 2:
        return Decision("پیرو جفت", OPPOSITE[color], target)
    return None


def _classic(colors, seq, enabled, target):
    color, streak = _streak(colors)
    if enabled("pair_flip") and streak == 2:
        return Decision("پیرو جفت", OPPOSITE[color], target)
    if enabled("row_signal") and streak >= 4:
        return Decision("سیگنال ردیف", OPPOSITE[color], target)
    if enabled("streak_signal") and streak >= 6:
        return Decision("سیگنال استریک", color, target)
    if enabled("value_bet") and seq:
        value = float(seq[-1][0])
        for ref, bet in VALUE_BETS:
            if abs(value - ref) <= 0.02:
                return Decision("شرط ارزشی", bet, target)
    return None
