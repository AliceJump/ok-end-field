"""Temporal matching for cloud-game team entry buttons."""

from collections import deque
from math import ceil

_MIN_SAMPLES = 6
_MAX_SAMPLE_GAP = 0.5
_ENTRY_TIMEOUT = 10


class EntryButtonWindow:
    """Require a spatially consistent majority over a full observation window."""

    def __init__(self, tolerance, window=1.0):
        self.samples = deque()
        self.tolerance = tolerance
        self.window = window

    def add(self, now, match):
        if self.samples and now - self.samples[-1][0] > _MAX_SAMPLE_GAP:
            self.samples.clear()
        self.samples.append((now, match))
        # Slow but continuous capture may need more than a second for six frames.
        while len(self.samples) > _MIN_SAMPLES and now - self.samples[1][0] > self.window + 1e-9:
            self.samples.popleft()
        if len(self.samples) < _MIN_SAMPLES or now - self.samples[0][0] < self.window - 1e-9 or match is None:
            return None
        x, y = match.x + match.width / 2, match.y + match.height / 2
        nearby = sum(
            candidate is not None
            and abs(candidate.x + candidate.width / 2 - x) <= self.tolerance
            and abs(candidate.y + candidate.height / 2 - y) <= self.tolerance
            for _, candidate in self.samples
        )
        return match if nearby >= ceil(len(self.samples) * 0.7) else None


def wait_entry_button(task, feature, box, *, time_out=_ENTRY_TIMEOUT):
    """Find a consistent button across a one-second window of sampled frames."""
    window = EntryButtonWindow(max(1, round(task.width * 8 / 1920)))
    deadline = task.active_time() + time_out
    last_hit = None

    def sample():
        nonlocal last_hit
        frame = task.frame  # wait_until refreshes the frame before calling the predicate
        now = task.active_time()
        if now > deadline + window.window:
            return None
        match = task.find_one(feature, box=box, threshold=0.72, frame=frame) if frame is not None else None
        if match is not None and now <= deadline:
            last_hit = now
        stable = window.add(now, match)
        if stable is not None:
            return stable
        # Sample at intervals even when the browser can return frames very quickly.
        task.sleep(0.1)
        return None

    result = task.wait_until(sample, time_out=time_out, settle_time=0, raise_if_not_found=False)
    # Only the initial entry may finish confirming a recent candidate. Keep the
    # short transition retries on their original budget.
    if result is not None or time_out != _ENTRY_TIMEOUT or last_hit is None:
        return result
    now = task.active_time()
    remaining = deadline + window.window - now
    if remaining <= 0 or now - last_hit > _MAX_SAMPLE_GAP:
        return None
    return task.wait_until(sample, time_out=remaining, settle_time=0, raise_if_not_found=False)
