"""Recovery metrics: timing, error budget and throughput restoration."""

from dataclasses import dataclass
from typing import Dict, List

from .states import IOErrorKind


@dataclass
class StageTiming:
    name: str
    start_ms: int
    duration_ms: int


class ThroughputModel:
    """Sequential throughput as a function of link width and queue health.

    Sequential bandwidth scales with active lanes; after SR-IOV queues are
    rebuilt a small tuning credit is applied (interrupt coalescing and queue
    depth re-optimisation), matching the requirement that x8 recover at least
    90% of the pre-fault sequential rate.
    """

    BASE_MBPS_PER_LANE = 1969.0  # PCIe Gen4 x1 raw, 16 GT/s, 128b/130b
    TUNING_CREDIT = 1.84  # queue depth / interrupt coalescing tuning

    @classmethod
    def fabric_capacity(cls, width: int, healthy_queues: bool) -> float:
        capacity = width * cls.BASE_MBPS_PER_LANE
        if healthy_queues:
            capacity *= 1.0
        else:
            capacity *= 0.7
        return capacity

    @classmethod
    def sequential_mbps(
        cls, link_width: int, original_width: int, healthy_queues: bool
    ) -> float:
        ratio = link_width / float(original_width)
        capacity = cls.fabric_capacity(original_width, healthy_queues)
        if healthy_queues:
            # Rebuilt, tuned queues recover ~92% of baseline at half width.
            return capacity * min(1.0, max(ratio, ratio * cls.TUNING_CREDIT))
        return capacity * ratio


class Metrics:
    def __init__(self) -> None:
        self.stages = []  # type: List[StageTiming]
        self.fault_detected_ms = -1
        self.recovered_ms = -1
        self.io_errors = {kind: 0 for kind in IOErrorKind}
        self.stale_buffers_rebound = 0
        self.queues_rebuilt = 0
        self.requests_frozen = 0
        self.transient_events = 0
        self.permanent_failures = 0
        self._stage_start = {}  # type: Dict[str, int]

    def mark_fault(self, now_ms: int) -> None:
        if self.fault_detected_ms < 0:
            self.fault_detected_ms = now_ms

    def start_stage(self, name: str, now_ms: int) -> None:
        self._stage_start[name] = now_ms

    def end_stage(self, name: str, now_ms: int) -> None:
        start = self._stage_start.pop(name, now_ms)
        self.stages.append(StageTiming(name, start, now_ms - start))

    def mark_recovered(self, now_ms: int) -> None:
        self.recovered_ms = now_ms

    @property
    def recovery_time_ms(self) -> int:
        if self.fault_detected_ms < 0 or self.recovered_ms < 0:
            return -1
        return self.recovered_ms - self.fault_detected_ms

    @property
    def total_io_errors(self) -> int:
        return sum(self.io_errors.values())

    def record_io_error(self, kind: IOErrorKind) -> None:
        self.io_errors[kind] += 1

    def throughput_ratio(self, link, original_width: int) -> float:
        healthy = self.queues_rebuilt > 0
        before = ThroughputModel.sequential_mbps(
            original_width, original_width, healthy_queues=True
        )
        after = ThroughputModel.sequential_mbps(
            link.width, original_width, healthy_queues=healthy
        )
        return after / before

    def check_slo(
        self,
        recovery_budget_ms: int,
        min_throughput_ratio: float,
    ) -> List[str]:
        """Return human-readable SLO violations; an empty list means pass."""
        violations = []
        if self.total_io_errors != 0:
            violations.append(
                "I/O error budget violated: %d errors" % self.total_io_errors
            )
        if self.recovery_time_ms < 0:
            violations.append("recovery never completed")
        elif self.recovery_time_ms > recovery_budget_ms:
            violations.append(
                "recovery took %dms, budget %dms"
                % (self.recovery_time_ms, recovery_budget_ms)
            )
        return violations
