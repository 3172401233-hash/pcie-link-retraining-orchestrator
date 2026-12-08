"""State machine coordinating isolation, re-enumeration and recovery."""

from typing import List, Optional

from .clock import VirtualClock
from .devices import (
    NVMeDevice,
    PcieDevice,
    SRIOVPhysicalFunction,
)
from .exceptions import RecoveryTimeoutError
from .ioengine import IOEngine
from .link import PcieLink
from .metrics import Metrics
from .states import (
    DeviceState,
    IOErrorKind,
    LinkState,
    OrchestratorState,
)
from .topology import Topology


class Orchestrator:
    """Drives the whole recovery sequence against the virtual clock.

    Stage budget (total ~2.6s, inside the 5s SLO):
      detect+isolate   50ms
      retrain window   link.retrain_ms (800ms default)
      re-enumeration   350ms
      queue rebuild    450ms
      I/O replay       250ms

    A separate 4200ms grace window decides whether a vanished device is
    permanently gone; brief disappearances resolve inside it and are never
    escalated.
    """

    ISOLATE_MS = 50
    REENUMERATE_MS = 350
    REBUILD_MS = 450
    REPLAY_MS = 250
    PERMANENT_GRACE_MS = 4200
    RECOVERY_BUDGET_MS = 5000
    MIN_THROUGHPUT_RATIO = 0.90

    def __init__(
        self,
        clock: VirtualClock,
        link: PcieLink,
        topology: Topology,
        io_engine: IOEngine,
        metrics: Optional[Metrics] = None,
    ) -> None:
        self.clock = clock
        self.link = link
        self.topology = topology
        self.io = io_engine
        self.metrics = metrics or Metrics()
        self.state = OrchestratorState.HEALTHY
        self._fault_signalled = False
        self._recovered_devices = []  # type: List[PcieDevice]
        self._permanent_missing = []  # type: List[PcieDevice]
        self.link.add_listener(self._on_link_event)

    # ------------------------------------------------------------------
    # Fault injection / detection
    # ------------------------------------------------------------------
    def trigger_link_fault(
        self, target_width: int = None, isolate_immediately: bool = False
    ) -> None:
        """Inject a width-degrading retrain, e.g. x16 -> x8."""
        self.metrics.mark_fault(self.clock.now_ms)
        self.link.inject_retrain(target_width)
        if isolate_immediately:
            self.state = OrchestratorState.DETECTED
            self._isolate_fabric()
        else:
            self._schedule_detection()

    def trigger_transient_disappearance(
        self, device: PcieDevice, away_ms: int = 1200
    ) -> None:
        """Inject a brief device dropout that resolves on its own."""
        self.metrics.mark_fault(self.clock.now_ms)
        self.metrics.transient_events += 1
        self.topology.transient_disappear(device, away_ms)
        self._schedule_detection()

    def trigger_permanent_loss(self, device: PcieDevice) -> None:
        """Inject a device that never comes back on its own."""
        self.metrics.mark_fault(self.clock.now_ms)
        device.disappear()
        self._schedule_detection()

    def _on_link_event(self, event: str, snapshot) -> None:
        if event == "link_down" and not self._fault_signalled:
            self._fault_signalled = True

    def _schedule_detection(self) -> None:
        if self.state == OrchestratorState.HEALTHY:
            self.state = OrchestratorState.DETECTED
            self.clock.schedule(0, self._isolate_fabric)

    # ------------------------------------------------------------------
    # Stage 1: isolate before anything is re-enumerated
    # ------------------------------------------------------------------
    def _isolate_fabric(self) -> None:
        self.state = OrchestratorState.ISOLATING
        self.metrics.start_stage("isolate", self.clock.now_ms)
        self.metrics.requests_frozen += self.io.freeze_in_flight()
        for device in self.topology.physical_functions():
            device.isolate()
            if isinstance(device, SRIOVPhysicalFunction):
                device.disable_vfs()
                device.teardown_queues()
            elif isinstance(device, NVMeDevice):
                device.teardown_queues()
        self.metrics.end_stage("isolate", self.clock.now_ms + self.ISOLATE_MS)
        self.clock.schedule(self.ISOLATE_MS, self._await_retrain)

    # ------------------------------------------------------------------
    # Stage 2: let the link settle, then start re-enumeration
    # ------------------------------------------------------------------
    def _await_retrain(self) -> None:
        self.state = OrchestratorState.WAITING_RETRAIN
        self.metrics.start_stage("retrain", self.clock.now_ms)
        delay = max(0, self.link.retrain_ms - self.ISOLATE_MS)
        self.clock.schedule(max(delay, 1), self._start_reenumeration)

    def _start_reenumeration(self) -> None:
        if self.link.state != LinkState.L0:
            self.clock.schedule(50, self._start_reenumeration)
            return
        self.metrics.end_stage("retrain", self.clock.now_ms)
        self.state = OrchestratorState.REENUMERATING
        self.metrics.start_stage("reenumerate", self.clock.now_ms)
        self.topology.begin_reenumeration()
        self.clock.schedule(self.REENUMERATE_MS, self._scan_fabric)

    def _scan_fabric(self) -> None:
        """Scan, but keep waiting inside the grace window while devices are
        still absent. A reappearance is transient; only an absence that
        outlives the grace window is escalated as permanent."""
        missing = [
            device
            for device in self.topology.physical_functions()
            if not device.present
        ]
        elapsed = self.clock.now_ms - self.metrics.fault_detected_ms
        if missing and elapsed < self.PERMANENT_GRACE_MS:
            self.clock.schedule(100, self._scan_fabric)
            return
        self._complete_reenumeration()

    def _complete_reenumeration(self) -> None:
        recovered = self.topology.reenumerate(remap_bars=True)
        self._recovered_devices = recovered
        self._resolve_missing_devices()
        self.metrics.end_stage("reenumerate", self.clock.now_ms)
        self.clock.schedule(0, self._rebuild_queues)

    def _resolve_missing_devices(self) -> None:
        missing = self.topology.missing_devices()
        for device in missing:
            if not device.present:
                device.mark_failed()
                self._permanent_missing.append(device)
                self.metrics.permanent_failures += 1

    # ------------------------------------------------------------------
    # Stage 3: rebuild queue contexts and replay frozen I/O safely
    # ------------------------------------------------------------------
    def _rebuild_queues(self) -> None:
        self.state = OrchestratorState.RECOVERING
        self.metrics.start_stage("rebuild", self.clock.now_ms)
        for device in self._recovered_devices:
            if isinstance(device, SRIOVPhysicalFunction):
                device.rebuild_queues()
                device.enable_vfs()
                self.metrics.queues_rebuilt += 1
            elif isinstance(device, NVMeDevice):
                device.rebuild_queues()
                self.metrics.queues_rebuilt += 1
        self.metrics.end_stage(
            "rebuild", self.clock.now_ms + self.REBUILD_MS
        )
        self.clock.schedule(self.REBUILD_MS, self._replay_io)

    def _replay_io(self) -> None:
        self.metrics.stale_buffers_rebound += self.io.rebind_stale_buffers()
        self.metrics.start_stage("replay", self.clock.now_ms)
        replayed = self.io.replay_frozen()
        self.metrics.end_stage("replay", self.clock.now_ms + self.REPLAY_MS)
        self.clock.schedule(self.REPLAY_MS, lambda: self._finalize(replayed))

    def _finalize(self, replayed: int) -> None:
        for kind, count in self.io.error_counts_snapshot().items():
            self.metrics.io_errors[kind] += count
        self.metrics.requests_frozen = self.io.ever_frozen
        self.metrics.mark_recovered(self.clock.now_ms)
        if self._permanent_missing:
            self.state = OrchestratorState.DEGRADED
        else:
            self.state = OrchestratorState.RECOVERED
        self._assert_slo()

    def _assert_slo(self) -> None:
        violations = self.metrics.check_slo(
            self.RECOVERY_BUDGET_MS, self.MIN_THROUGHPUT_RATIO
        )
        # Throughput SLO only applies when the full fabric survived.
        if (
            not self._permanent_missing
            and self.throughput_ratio() < self.MIN_THROUGHPUT_RATIO
        ):
            violations.append(
                "throughput ratio %.2f below required %.2f"
                % (self.throughput_ratio(), self.MIN_THROUGHPUT_RATIO)
            )
        if violations:
            raise RecoveryTimeoutError("; ".join(violations))
        self.io.assert_no_rejected_io()

    # ------------------------------------------------------------------
    # Helpers used by tests and the demo entry point
    # ------------------------------------------------------------------
    def run(self, max_ms: int = 20000) -> None:
        self.clock.run_until_idle(max_ms)

    def recovered_devices(self) -> List[PcieDevice]:
        return list(self._recovered_devices)

    def permanent_missing(self) -> List[PcieDevice]:
        return list(self._permanent_missing)

    def throughput_ratio(self) -> float:
        return self.metrics.throughput_ratio(
            self.link, self.link.original_width
        )
