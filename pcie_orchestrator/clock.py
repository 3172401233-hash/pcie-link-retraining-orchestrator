"""Deterministic virtual clock used by every simulated component."""

import heapq
from typing import Callable, List, Tuple


class VirtualClock:
    """Millisecond-resolution clock with a min-heap of scheduled callbacks.

    The simulator never sleeps on the wall clock. All timing is driven through
    this scheduler so recovery deadlines are reproducible and testable.
    """

    def __init__(self) -> None:
        self._now_ms = 0
        self._counter = 0
        self._heap = []  # type: List[Tuple[int, int, Callable[[], None]]]

    @property
    def now_ms(self) -> int:
        return self._now_ms

    def schedule(self, delay_ms: int, callback: Callable[[], None]) -> None:
        if delay_ms < 0:
            raise ValueError("delay_ms must be non-negative")
        self._counter += 1
        heapq.heappush(
            self._heap, (self._now_ms + delay_ms, self._counter, callback)
        )

    def run_until_idle(self, max_ms: int = 60000) -> None:
        """Fire callbacks in time order until none remain or the cap is hit."""
        deadline = self._now_ms + max_ms
        while self._heap:
            when_ms, _, callback = heapq.heappop(self._heap)
            if when_ms > deadline:
                heapq.heappush(self._heap, (when_ms, _, callback))
                break
            self._now_ms = when_ms
            callback()

    def advance_to(self, target_ms: int) -> None:
        """Run every callback scheduled at or before ``target_ms``."""
        if target_ms < self._now_ms:
            raise ValueError("cannot move the clock backwards")
        while self._heap and self._heap[0][0] <= target_ms:
            when_ms, _, callback = heapq.heappop(self._heap)
            self._now_ms = when_ms
            callback()
        self._now_ms = target_ms

    def pending(self) -> int:
        return len(self._heap)
