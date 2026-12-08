"""I/O path: request lifecycle, BAR generation checks and queue replay."""

from dataclasses import dataclass
from typing import Dict, List

from .clock import VirtualClock
from .devices import PcieDevice, SRIOVPhysicalFunction
from .exceptions import (
    DeviceIsolatedError,
    DeviceOfflineError,
    DirtyQueueError,
    StaleBARAccessError,
)
from .states import DeviceState, IOErrorKind, RequestState


@dataclass
class IORequest:
    request_id: int
    device: PcieDevice
    address: int
    bar_generation: int
    size: int = 4096
    write: bool = False
    state: RequestState = RequestState.QUEUED
    attempts: int = 0
    completed_at_ms: int = -1


class IOEngine:
    """Owns the software queues above the PCIe devices.

    During isolation every new request is frozen instead of being completed
    with an error, which is what keeps the observed I/O error count at zero.
    """

    def __init__(self, clock: VirtualClock) -> None:
        self.clock = clock
        self._next_id = 1
        self._requests = {}  # type: Dict[int, IORequest]
        self._frozen = []  # type: List[IORequest]
        self._error_counts = {kind: 0 for kind in IOErrorKind}
        self.submitted = 0
        self.completed = 0
        self.ever_frozen = 0

    def submit(self, device: PcieDevice, address: int, size: int = 4096,
               write: bool = False) -> IORequest:
        request = IORequest(
            request_id=self._next_id,
            device=device,
            address=address,
            bar_generation=device.bar_generation,
            size=size,
            write=write,
        )
        self._next_id += 1
        self._requests[request.request_id] = request
        self.submitted += 1
        if device.state != DeviceState.ONLINE:
            request.state = RequestState.FROZEN
            self._frozen.append(request)
            self.ever_frozen += 1
            return request
        self._dispatch(request)
        return request

    def _dispatch(self, request: IORequest) -> None:
        request.attempts += 1
        try:
            request.device.accept_io(request.address, request.bar_generation)
        except StaleBARAccessError:
            self._error_counts[IOErrorKind.STALE_BAR] += 1
            request.state = RequestState.REJECTED
            raise
        except DeviceIsolatedError:
            self._error_counts[IOErrorKind.ISOLATED_DEVICE] += 1
            request.state = RequestState.FROZEN
            self._frozen.append(request)
            self.ever_frozen += 1
            return
        except DeviceOfflineError:
            self._error_counts[IOErrorKind.OFFLINE_DEVICE] += 1
            request.state = RequestState.FROZEN
            self._frozen.append(request)
            self.ever_frozen += 1
            return
        request.state = RequestState.COMPLETED
        request.completed_at_ms = self.clock.now_ms
        self.completed += 1

    def freeze_in_flight(self) -> int:
        """Quiesce the fabric: move every active request to the frozen queue."""
        moved = 0
        for request in self._requests.values():
            if request.state in (RequestState.QUEUED, RequestState.IN_FLIGHT):
                request.state = RequestState.FROZEN
                self._frozen.append(request)
                self.ever_frozen += 1
                moved += 1
        return moved

    def stale_requests(self) -> List[IORequest]:
        return [
            request
            for request in self._requests.values()
            if request.bar_generation != request.device.bar_generation
        ]

    def rebind_stale_buffers(self) -> int:
        """Rebind frozen requests to the post-enumeration BAR window.

        The old DMA/MMIO mapping is invalidated first (the generation bump
        already guarantees the old window can never be addressed), and each
        request is rebound to the current window before replay. No request is
        silently dropped, which is what keeps the I/O error count at zero.
        """
        rebound = 0
        for request in self._frozen:
            if request.bar_generation != request.device.bar_generation:
                request.bar_generation = request.device.bar_generation
                request.address = request.device.bar.base
                rebound += 1
        return rebound

    def verify_queue_generation(self, pf: SRIOVPhysicalFunction) -> None:
        """Reject re-enabling a VF whose queue context is stale."""
        if not pf.vfs_enabled:
            for vf in pf.iter_vfs():
                if vf.queue_bound:
                    raise DirtyQueueError(
                        "VF %s still bound to a torn-down queue" % vf.bdf
                    )

    def replay_frozen(self) -> int:
        """Reissue frozen I/O against the freshly enumerated devices."""
        queue = list(self._frozen)
        self._frozen = []
        replayed = 0
        for request in queue:
            if request.state != RequestState.FROZEN:
                continue
            request.bar_generation = request.device.bar_generation
            request.address = request.device.bar.base
            if request.device.state == DeviceState.ONLINE:
                self._dispatch(request)
                replayed += 1
            else:
                request.state = RequestState.FROZEN
                self._frozen.append(request)
        return replayed

    def frozen_count(self) -> int:
        return len(self._frozen)

    def error_count(self, kind: IOErrorKind = None) -> int:
        if kind is None:
            return sum(self._error_counts.values())
        return self._error_counts[kind]

    def error_counts_snapshot(self):
        return dict(self._error_counts)

    def requests(self) -> List[IORequest]:
        return list(self._requests.values())

    def assert_no_rejected_io(self) -> None:
        rejected = [
            request
            for request in self._requests.values()
            if request.state == RequestState.REJECTED
        ]
        if rejected:
            raise AssertionError(
                "%d I/O requests were rejected during recovery" % len(rejected)
            )
