"""Simulated PCIe link with width degradation and retraining timing."""

from dataclasses import dataclass

from .clock import VirtualClock
from .states import LinkState


@dataclass
class LinkSnapshot:
    state: LinkState
    width: int
    gen: int


class PcieLink:
    """Models the upstream link shared by every device on the fabric.

    A real slot reports the link through the PCIe capability registers. Here
    the same information is exposed as plain state plus an event hook so the
    orchestrator can react to width changes deterministically.
    """

    def __init__(
        self,
        clock: VirtualClock,
        width: int = 16,
        gen: int = 4,
        retrain_ms: int = 800,
    ) -> None:
        self.clock = clock
        self._state = LinkState.L0
        self._width = width
        self._original_width = width
        self.gen = gen
        self.retrain_ms = retrain_ms
        self._degraded_width = max(1, width // 2)
        self._listeners = []

    @property
    def state(self) -> LinkState:
        return self._state

    @property
    def width(self) -> int:
        return self._width

    @property
    def original_width(self) -> int:
        return self._original_width

    @property
    def degraded(self) -> bool:
        return self._width < self._original_width

    def add_listener(self, callback) -> None:
        self._listeners.append(callback)

    def _emit(self, event: str) -> None:
        for callback in list(self._listeners):
            callback(event, self.snapshot())

    def snapshot(self) -> LinkSnapshot:
        return LinkSnapshot(self._state, self._width, self.gen)

    def inject_retrain(self, target_width: int = None) -> None:
        """Drop the link and schedule recovery at the degraded width."""
        if self._state != LinkState.L0:
            raise RuntimeError("link is already retraining or down")
        if target_width is None:
            target_width = self._degraded_width
        self._state = LinkState.DOWN
        self._width = 0
        self._emit("link_down")
        self.clock.schedule(
            self.retrain_ms, lambda: self._finish_retrain(target_width)
        )

    def _finish_retrain(self, target_width: int) -> None:
        self._state = LinkState.RETRAINING
        self._emit("retraining")
        self._width = target_width
        self._state = LinkState.L0
        self._emit("link_up")

    def is_usable(self) -> bool:
        return self._state == LinkState.L0 and self._width > 0
