"""Exact stake progression after a confirmed personal-bet outcome."""
from decimal import Decimal, ROUND_HALF_UP, localcontext


class StakeProgression:
    CASHOUT_TARGETS = (1.90, 1.70, 1.60, 1.40)

    def __init__(self, base, max_doublings=None, cashout_start=1.9):
        self.base = Decimal(str(base))
        if not self.base.is_finite() or self.base <= 0:
            raise ValueError('مبلغ پایه باید مثبت باشد')
        self.cashout_start = Decimal(str(cashout_start))
        if not self.cashout_start.is_finite() or self.cashout_start <= 1:
            raise ValueError('ضریب شروع کش‌اوت باید بیشتر از ۱ باشد')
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
    def cashout_target(self):
        index = min(self.losses, len(self.CASHOUT_TARGETS) - 1)
        default_target = Decimal(str(self.CASHOUT_TARGETS[index]))
        scale = (self.cashout_start - Decimal('1')) / Decimal('.9')
        target = Decimal('1') + (default_target - Decimal('1.9')) * scale
        return float(target.quantize(Decimal('.1'), rounding=ROUND_HALF_UP))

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
