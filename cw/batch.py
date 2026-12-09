"""Ten observed results followed by a fixed six-round plan."""
from __future__ import annotations

from .rules import Decision, evaluate


class Batch:
    def __init__(self, observe_count: int = 10, play_count: int = 6):
        self.observe_count = max(1, int(observe_count or 10))
        self.play_count = max(1, int(play_count or 6))
        self.samples = []
        self.previous = []
        self.plan = ()
        self.completed = 0
        self._seed_only = False

    def observe(self, pairs, *, resync_on_gap=False):
        """Merge overlapping history windows; never count repeated screenshots."""
        pairs = list(pairs)
        if not pairs:
            return []
        if not self.previous:
            if self._seed_only:
                self.previous = pairs
                self._seed_only = False
                return []
            fresh = pairs
        else:
            overlap = 0
            for size in range(min(len(self.previous), len(pairs)), 1, -1):
                if all(abs(a[0] - b[0]) < .011
                       for a, b in zip(self.previous[-size:], pairs[:size])):
                    overlap = size
                    break
            if not overlap:
                if not resync_on_gap or self.plan:
                    return []
                # Restart observations from the verified row after a gap.
                self.samples.clear()
            fresh = pairs[overlap:]
        self.previous = pairs
        if not self.plan:
            self.samples.extend(fresh[:max(0, self.observe_count - len(self.samples))])
        return fresh

    def prepare(self, mode, enabled, target):
        if len(self.samples) < self.observe_count or self.plan:
            return
        # Descriptive heuristic, capped by the configured exit target.
        # Both modes cap the same way, so the plan is comparable.
        ordered = sorted(v for v, _ in self.samples)
        # A short observation window (observe_count below four) has no fourth
        # smallest value; it caps at its newest result instead of stopping the run.
        floor = ordered[min(3, len(ordered) - 1)]
        target = round(max(1.10, min(float(target), floor)), 2)
        decision = evaluate(mode, self.samples, enabled, target)
        if decision is None:
            counts = {c: sum(color == c for _, color in self.samples)
                      for c in ('red', 'green', 'yellow')}
            color = max(counts, key=counts.get)
            decision = Decision('فراوان‌ترین رنگ در ۱۰ نتیجه', color, target)
        self.plan = (decision,) * self.play_count

    def restart(self):
        """Seed the current window without counting it, then collect ten fresh results."""
        self.samples = []
        self.previous = []
        self._seed_only = True
        self.plan = ()
        self.completed = 0

    @property
    def done(self):
        return self.completed >= self.play_count

    @property
    def next(self):
        return self.plan[self.completed] if self.plan and not self.done else None
