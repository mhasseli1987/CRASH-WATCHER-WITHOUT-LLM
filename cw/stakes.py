"""Exact stake progression after a confirmed personal-bet outcome."""
from decimal import Decimal, localcontext


class StakeProgression:
    def __init__(self, base):
        self.base = Decimal(str(base))
        if not self.base.is_finite() or self.base <= 0:
            raise ValueError('مبلغ پایه باید مثبت باشد')
        self.losses = 0

    @property
    def amount(self):
        with localcontext() as context:
            context.prec = max(28, len(self.base.as_tuple().digits) + self.losses + 2)
            return self.base * (Decimal(2) ** self.losses)

    def settle(self, outcome):
        if outcome == 'win':
            self.losses = 0
        elif outcome == 'loss':
            self.losses += 1
        else:
            raise ValueError('نتیجهٔ شرط تأیید نشده است')
        return self.amount
