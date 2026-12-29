"""Exact stake and cash-out progressions after confirmed outcomes."""
from decimal import Decimal, InvalidOperation, ROUND_CEILING, localcontext

# Classic runs a fixed cycle of up to five stages: base stake + four recovery amounts.
DEFAULT_CLASSIC_CASHOUT_STAGES = (1.25, 1.30, 1.35, 1.40, 1.45)
DEFAULT_CLASSIC_RECOVERY_STAKES = ("6", "8", "10", "12")


def _positive_decimal(value, minimum=Decimal("0")):
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError, AttributeError):
        return None
    if not number.is_finite() or number <= minimum:
        return None
    return number


def parse_recovery_stakes(values, limit=4):
    """Positive absolute recovery stakes, in order, at most ``limit`` items."""
    parsed = []
    for value in values or ():
        number = _positive_decimal(value)
        if number is not None:
            parsed.append(number)
    return tuple(parsed[:limit])


def parse_cashout_targets(values, limit=5):
    """Cash-out multipliers above 1.0; padded to ``limit`` with the last value."""
    parsed = []
    for value in values or ():
        number = _positive_decimal(value, minimum=Decimal("1"))
        if number is not None:
            parsed.append(float(number))
    if not parsed:
        return None
    parsed = parsed[:limit]
    while len(parsed) < limit:
        parsed.append(parsed[-1] if parsed else DEFAULT_CLASSIC_CASHOUT_STAGES[len(parsed)])
    return tuple(parsed)


class StakeProgression:
    CASHOUT_TARGETS_BY_RISK = {
        "HIGH": (1.90, 1.70, 1.60, 1.40, 1.35, 1.25),
        "LOW": (1.60, 1.50, 1.40, 1.30, 1.35, 1.25),
        "VERY LOW": (1.40, 1.30),
    }
    CASHOUT_TARGETS = CASHOUT_TARGETS_BY_RISK["HIGH"]

    def __init__(self, base, max_doublings=None, risk_level="HIGH", mode="classic",
                 cashout_targets=None, recovery_stakes=None):
        self.base = Decimal(str(base))
        if not self.base.is_finite() or self.base <= 0:
            raise ValueError('مبلغ پایه باید مثبت باشد')
        self.risk_level = str(risk_level).strip().upper()
        if self.risk_level not in self.CASHOUT_TARGETS_BY_RISK:
            self.risk_level = "HIGH"
        self.CASHOUT_TARGETS = self.CASHOUT_TARGETS_BY_RISK[self.risk_level]
        self.max_doublings = (len(self.CASHOUT_TARGETS) - 1 if max_doublings is None
                              else max(0, int(max_doublings)))
        if self.risk_level == "VERY LOW":
            self.max_doublings = min(1, self.max_doublings)
        self.classic_recovery = mode == "classic" and self.risk_level == "VERY LOW"
        self._stage_amounts = None
        self._cyclic_classic = False

        custom_recovery = parse_recovery_stakes(recovery_stakes) if mode == "classic" else ()
        if custom_recovery:
            # Fixed Classic cycle: base stake + up to four recovery amounts.
            # Win or loss, each hand advances to the next stage and the cycle
            # wraps to base after the last stage.
            self._stage_amounts = (self.base,) + custom_recovery
            self._cyclic_classic = True
            self.max_doublings = len(custom_recovery)
            targets = parse_cashout_targets(cashout_targets)
            if targets is None:
                targets = parse_cashout_targets(
                    self.CASHOUT_TARGETS_BY_RISK["VERY LOW"] + (1.35, 1.40, 1.45))
            required = len(self._stage_amounts)
            if len(targets) < required:
                targets = tuple(targets) + (targets[-1],) * (required - len(targets))
            self.CASHOUT_TARGETS = tuple(targets[:required])
        elif self.classic_recovery:
            self.CASHOUT_TARGETS = (1.25, 1.30)
        self.reset()

    @property
    def amount(self):
        if self._stage_amounts is not None:
            return self._stage_amounts[min(self.losses, len(self._stage_amounts) - 1)]
        with localcontext() as context:
            context.prec = max(28, len(self.base.as_tuple().digits) + self.losses + 2)
            if self.risk_level == "VERY LOW" and self.losses:
                if self.classic_recovery:
                    return self.base * 4
                # Only net winnings cover the previous stake.
                margin = Decimal(str(self.cashout_target)) - 1
                unit = Decimal(1).scaleb(min(-2, self.base.as_tuple().exponent))
                context.prec = max(context.prec, self.base.adjusted() - unit.as_tuple().exponent + 5)
                return (self.base / margin).quantize(unit, rounding=ROUND_CEILING).normalize()
            return self.base * (Decimal(2) ** self.losses)

    @property
    def at_limit(self):
        if self._cyclic_classic:
            return False
        return self.losses >= self.max_doublings

    @property
    def remaining_rounds(self):
        """Bets still needed to finish the ladder or fixed Classic cycle."""
        if self._cyclic_classic:
            count = len(self._stage_amounts)
            return count - self.losses if self.losses else 0
        return self.max_doublings - self.losses + 1 if self.losses > 0 else 0

    @property
    def cashout_target(self):
        return self.CASHOUT_TARGETS[min(self.losses, len(self.CASHOUT_TARGETS) - 1)]

    @property
    def cashout_targets(self):
        return self.CASHOUT_TARGETS

    def prepare_color(self, color):
        """Keep the one-shot recovery pending across all colors."""
        if self.risk_level != "VERY LOW" and str(color).lower() == 'yellow':
            self.reset()
        return self.amount

    def reset(self):
        self.losses = 0

    def settle(self, outcome):
        if outcome not in ('win', 'loss'):
            raise ValueError('نتیجهٔ شرط تأیید نشده است')
        if self._cyclic_classic:
            self.losses = (self.losses + 1) % len(self._stage_amounts)
            return self.amount
        if outcome == 'win':
            self.reset()
        else:
            if self.at_limit:
                self.reset()
            else:
                self.losses += 1
        return self.amount
