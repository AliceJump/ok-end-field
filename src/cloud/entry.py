"""Temporal matching for cloud-game team entry buttons."""

from collections import deque
from math import ceil


class EntryButtonWindow:
    """Require a spatially consistent majority over a full observation window."""

    def __init__(self, tolerance, window=1.0):
        self.samples = deque()
        self.tolerance = tolerance
        self.window = window

    def add(self, now, match):
        self.samples.append((now, match))
        while len(self.samples) > 1 and now - self.samples[1][0] > self.window + 1e-9:
            self.samples.popleft()
        if len(self.samples) < 6 or now - self.samples[0][0] < self.window - 1e-9 or match is None:
            return None
        x, y = match.x + match.width / 2, match.y + match.height / 2
        nearby = sum(
            candidate is not None
            and abs(candidate.x + candidate.width / 2 - x) <= self.tolerance
            and abs(candidate.y + candidate.height / 2 - y) <= self.tolerance
            for _, candidate in self.samples
        )
        return match if nearby >= ceil(len(self.samples) * 0.7) else None


def wait_entry_button(task, feature, box, *, time_out=10):
    """Find a consistent button across a one-second window of sampled frames."""
    window = EntryButtonWindow(max(1, round(task.width * 8 / 1920)))

    def sample():
        frame = task.frame  # wait_until refreshes the frame before calling the predicate
        now = task.active_time()
        match = task.find_one(feature, box=box, threshold=0.72, frame=frame) if frame is not None else None
        stable = window.add(now, match)
        if stable is not None:
            return stable
        # Sample at intervals even when the browser can return frames very quickly.
        task.sleep(0.1)
        return None

    return task.wait_until(sample, time_out=time_out, settle_time=0, raise_if_not_found=False)
