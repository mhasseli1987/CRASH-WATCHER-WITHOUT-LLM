"""Exact stake and cash-out progressions after confirmed outcomes."""
from decimal import Decimal, localcontext


class StakeProgression:
    CASHOUT_TARGETS_BY_RISK = {
        "HIGH": (1.90, 1.70, 1.60, 1.40, 1.35, 1.25),
        "LOW": (1.60, 1.50, 1.40, 1.30, 1.35, 1.25),
    }
    CASHOUT_TARGETS = CASHOUT_TARGETS_BY_RISK["HIGH"]

    def __init__(self, base, max_doublings=None, risk_level="HIGH"):
        self.base = Decimal(str(base))
        if not self.base.is_finite() or self.base <= 0:
            raise ValueError('مبلغ پایه باید مثبت باشد')
        self.risk_level = str(risk_level).strip().upper()
        if self.risk_level not in self.CASHOUT_TARGETS_BY_RISK:
            self.risk_level = "HIGH"
        self.CASHOUT_TARGETS = self.CASHOUT_TARGETS_BY_RISK[self.risk_level]
        self.max_doublings = (len(self.CASHOUT_TARGETS) - 1 if max_doublings is None
                              else max(0, int(max_doublings)))
        self.losses = 0

    @property
    def amount(self):
        with localcontext() as context:
            context.prec = max(28, len(self.base.as_tuple().digits) + self.losses + 2)
            return self.base * (Decimal(2) ** self.losses)

    @property
    def at_limit(self):
        return self.losses >= self.max_doublings

    @property
    def remaining_rounds(self):
        """Bets still needed to finish the ladder (0 when it is at base)."""
        return self.max_doublings - self.losses + 1 if self.losses > 0 else 0

    @property
    def cashout_target(self):
        return self.CASHOUT_TARGETS[min(self.losses, len(self.CASHOUT_TARGETS) - 1)]

    @property
    def cashout_targets(self):
        return self.CASHOUT_TARGETS

    def prepare_color(self, color):
        """Use the base stake for yellow; retain progression for other colors."""
        if str(color).lower() == 'yellow':
            self.reset()
        return self.amount

    def reset(self):
        self.losses = 0

    def settle(self, outcome):
        if outcome == 'win':
            self.reset()
        elif outcome == 'loss':
            if self.at_limit:
                self.reset()
            else:
                self.losses += 1
        else:
            raise ValueError('نتیجهٔ شرط تأیید نشده است')
        return self.amount
