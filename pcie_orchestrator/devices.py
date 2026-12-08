"""Simulated PCIe devices: plain NVMe, SR-IOV PF and virtual functions."""

from dataclasses import dataclass
from typing import Dict, List, Optional

from .clock import VirtualClock
from .exceptions import DeviceIsolatedError, DeviceOfflineError, StaleBARAccessError
from .states import DeviceState


@dataclass
class BARWindow:
    base: int
    size: int
    generation: int

    def contains(self, address: int) -> bool:
        return self.base <= address < self.base + self.size


@dataclass
class DeviceIdentity:
    """Stable identifiers that survive BDF/BAR changes."""

    serial: str
    vendor_id: int
    device_id: int
    subsystem_id: int


class PcieDevice:
    """Base PCIe function with BAR ownership and presence lifecycle."""

    BAR_SIZE = 0x10000

    def __init__(
        self,
        bdf: str,
        identity: DeviceIdentity,
        clock: VirtualClock,
        bar_base: int = 0,
    ) -> None:
        self.bdf = bdf
        self.identity = identity
        self.clock = clock
        self.state = DeviceState.ONLINE
        self._bar_generation = 1
        self._bar = BARWindow(bar_base, self.BAR_SIZE, self._bar_generation)
        self.disappear_count = 0
        self.reenumeration_count = 0
        self.present = True
        self.history = []  # type: List[str]

    @property
    def bar(self) -> BARWindow:
        return self._bar

    @property
    def bar_generation(self) -> int:
        return self._bar_generation

    def matches(self, candidate: "PcieDevice") -> bool:
        """Identity match used after re-enumeration (BDF alone is unstable)."""
        return self.identity == candidate.identity

    def isolate(self) -> None:
        if self.state in (DeviceState.ONLINE, DeviceState.OFFLINE):
            self._record("isolate")
            self.state = DeviceState.ISOLATED

    def disappear(self) -> None:
        self.disappear_count += 1
        self.present = False
        self._record("disappear")
        self.state = DeviceState.OFFLINE

    def reappear(self) -> None:
        self.present = True
        self._record("reappear")
        if self.state != DeviceState.REENUMERATING:
            self.state = DeviceState.ISOLATED

    def begin_reenumeration(self) -> None:
        self._record("begin_reenumeration")
        self.state = DeviceState.REENUMERATING

    def reenumerate(self, new_bdf: Optional[str] = None) -> int:
        """Bring the device back with a fresh BAR window.

        The BAR generation is bumped every time so any request that captured
        the old window can be recognised and blocked.
        """
        if new_bdf is not None:
            self.bdf = new_bdf
        self._bar_generation += 1
        self._bar = BARWindow(
            self._bar.base, self.BAR_SIZE, self._bar_generation
        )
        self.reenumeration_count += 1
        self.present = True
        self._record("reenumerate")
        self.state = DeviceState.ONLINE
        return self._bar_generation

    def mark_failed(self) -> None:
        self._record("failed")
        self.state = DeviceState.FAILED

    def remap_bar(self, new_base: int) -> None:
        self._bar_generation += 1
        self._bar = BARWindow(new_base, self.BAR_SIZE, self._bar_generation)
        self._record("remap_bar")

    def accept_io(self, address: int, bar_generation: int) -> None:
        """Gate every simulated MMIO access."""
        if self.state == DeviceState.OFFLINE:
            raise DeviceOfflineError(
                "device %s is not present on the bus" % self.bdf
            )
        if self.state in (DeviceState.ISOLATED, DeviceState.REENUMERATING):
            raise DeviceIsolatedError(
                "device %s is isolated for re-enumeration" % self.bdf
            )
        if bar_generation != self._bar_generation:
            raise StaleBARAccessError(
                "stale BAR generation %s for device %s, current generation %s"
                % (bar_generation, self.bdf, self._bar_generation)
            )
        if not self._bar.contains(address):
            raise StaleBARAccessError(
                "address 0x%x outside current BAR of %s" % (address, self.bdf)
            )

    def _record(self, event: str) -> None:
        self.history.append("%d:%s" % (self.clock.now_ms, event))


class NVMeDevice(PcieDevice):
    """NVMe controller with an admin and per-namespace I/O queue set."""

    def __init__(self, bdf: str, identity: DeviceIdentity, clock: VirtualClock,
                 bar_base: int = 0, namespaces: int = 1) -> None:
        super().__init__(bdf, identity, clock, bar_base)
        self.namespaces = namespaces
        self.queues_initialized = True
        self.queue_generation = 1

    def teardown_queues(self) -> None:
        self.queues_initialized = False
        self._record("teardown_queues")

    def rebuild_queues(self) -> None:
        self.queue_generation += 1
        self.queues_initialized = True
        self._record("rebuild_queues")


class VirtualFunction(PcieDevice):
    """An SR-IOV VF; its queue state lives inside the owning PF."""

    def __init__(self, vfid: int, bdf: str, identity: DeviceIdentity,
                 clock: VirtualClock, bar_base: int = 0) -> None:
        super().__init__(bdf, identity, clock, bar_base)
        self.vfid = vfid
        self.enabled = True
        self.queue_bound = True

    def disable(self) -> None:
        self.enabled = False
        self.queue_bound = False
        self.state = DeviceState.ISOLATED
        self._record("vf_disable")

    def enable(self) -> None:
        self.enabled = True
        self.state = DeviceState.ONLINE
        self._record("vf_enable")


class SRIOVPhysicalFunction(PcieDevice):
    """PF that owns a pool of VFs and their shared queue context."""

    def __init__(self, bdf: str, identity: DeviceIdentity, clock: VirtualClock,
                 bar_base: int = 0, vf_count: int = 4,
                 vf_bar_base: int = 0x100000) -> None:
        super().__init__(bdf, identity, clock, bar_base)
        self.vf_count = vf_count
        self.vfs_enabled = True
        self.queue_generation = 1
        self.vfs = {}  # type: Dict[int, VirtualFunction]
        for vfid in range(vf_count):
            vf_identity = DeviceIdentity(
                serial="%s-vf%d" % (identity.serial, vfid),
                vendor_id=identity.vendor_id,
                device_id=identity.device_id + 1,
                subsystem_id=identity.subsystem_id,
            )
            vf_bdf = "%s.%d" % (bdf, vfid)
            self.vfs[vfid] = VirtualFunction(
                vfid, vf_bdf, vf_identity, clock,
                bar_base=vf_bar_base + vfid * self.BAR_SIZE,
            )

    def disable_vfs(self) -> None:
        self.vfs_enabled = False
        for vf in self.vfs.values():
            vf.disable()
        self._record("disable_vfs")

    def teardown_queues(self) -> None:
        for vf in self.vfs.values():
            vf.queue_bound = False
        self._record("teardown_vf_queues")

    def rebuild_queues(self) -> None:
        self.queue_generation += 1
        for vf in self.vfs.values():
            vf.queue_bound = True
        self._record("rebuild_vf_queues")

    def enable_vfs(self) -> None:
        self.vfs_enabled = True
        for vf in self.vfs.values():
            vf.enable()
        self._record("enable_vfs")

    def all_vfs_online(self) -> bool:
        return all(
            vf.state == DeviceState.ONLINE and vf.queue_bound
            for vf in self.vfs.values()
        )

    def iter_vfs(self):
        return list(self.vfs.values())
