"""Fabric topology: presence tracking, transient disappearance, re-enumeration."""

from typing import Dict, List, Optional

from .clock import VirtualClock
from .devices import PcieDevice, SRIOVPhysicalFunction
from .states import DeviceState


class Topology:
    """Registry of the devices visible on the simulated bus."""

    def __init__(self, clock: VirtualClock) -> None:
        self.clock = clock
        self._devices = {}  # type: Dict[str, PcieDevice]
        self._by_serial = {}  # type: Dict[str, PcieDevice]
        self.events = []  # type: List[str]

    def register(self, device: PcieDevice) -> None:
        self._devices[device.bdf] = device
        self._by_serial[device.identity.serial] = device
        if isinstance(device, SRIOVPhysicalFunction):
            for vf in device.iter_vfs():
                self._by_serial[vf.identity.serial] = vf

    def all_devices(self) -> List[PcieDevice]:
        devices = []
        for device in self._devices.values():
            devices.append(device)
            if isinstance(device, SRIOVPhysicalFunction):
                devices.extend(device.iter_vfs())
        return devices

    def physical_functions(self) -> List[PcieDevice]:
        return list(self._devices.values())

    def get(self, bdf: str) -> Optional[PcieDevice]:
        return self._devices.get(bdf)

    def get_by_serial(self, serial: str) -> Optional[PcieDevice]:
        return self._by_serial.get(serial)

    def transient_disappear(self, device: PcieDevice, duration_ms: int) -> None:
        """Model a brief slot dropout: the device vanishes, then comes back.

        Reappearance is scheduled on the virtual clock; nothing here decides
        whether the event is permanent, that policy belongs to the
        orchestrator's grace window.
        """
        device.disappear()
        self.events.append(
            "%d:disappear:%s" % (self.clock.now_ms, device.bdf)
        )
        self.clock.schedule(duration_ms, lambda: self._reappear(device))

    def _reappear(self, device: PcieDevice) -> None:
        if device.present:
            return
        device.reappear()
        self.events.append(
            "%d:reappear:%s" % (self.clock.now_ms, device.bdf)
        )

    def begin_reenumeration(self) -> None:
        for device in self.physical_functions():
            if device.state in (DeviceState.ISOLATED, DeviceState.OFFLINE):
                device.begin_reenumeration()
                if isinstance(device, SRIOVPhysicalFunction):
                    for vf in device.iter_vfs():
                        vf.begin_reenumeration()

    def reenumerate(self, remap_bars: bool = False) -> List[PcieDevice]:
        """Re-enumerate the fabric and match devices by stable identity.

        Returns the recovered physical functions. Devices that never
        reappeared stay in OFFLINE/REENUMERATING and are reported separately
        through :meth:`missing_devices`.
        """
        recovered = []
        bar_cursor = 0x200000
        for device in self.physical_functions():
            if device.state == DeviceState.REENUMERATING:
                if not device.present:
                    continue
                new_bdf = self._new_bdf(device)
                device.reenumerate(new_bdf)
                if remap_bars:
                    device.remap_bar(bar_cursor)
                    bar_cursor += device.BAR_SIZE
                if isinstance(device, SRIOVPhysicalFunction):
                    self._reenumerate_vfs(device, bar_cursor)
                    bar_cursor += device.vf_count * device.BAR_SIZE
                recovered.append(device)
        self._reindex(recovered)
        self.events.append(
            "%d:reenumeration_complete" % self.clock.now_ms
        )
        return recovered

    def _reenumerate_vfs(
        self, pf: SRIOVPhysicalFunction, bar_cursor: int
    ) -> None:
        for vf in pf.iter_vfs():
            if vf.state != DeviceState.REENUMERATING:
                continue
            vf.reenumerate()
            vf.remap_bar(bar_cursor + vf.vfid * vf.BAR_SIZE)

    def missing_devices(self) -> List[PcieDevice]:
        """Physical functions that did not answer the enumeration scan."""
        return [
            device
            for device in self.physical_functions()
            if not device.present
            or device.state
            in (DeviceState.OFFLINE, DeviceState.REENUMERATING,
                DeviceState.FAILED)
        ]

    def _new_bdf(self, device: PcieDevice) -> str:
        # Keep the BDF stable in the common case; the identity match is what
        # correctness relies on regardless.
        return device.bdf

    def _reindex(self, recovered: List[PcieDevice]) -> None:
        # Rebuild the BDF index from every still-known function without
        # mutating the dict while it is being iterated.
        indexed = {}
        for device in self.all_devices():
            indexed[device.bdf] = device
        self._devices = indexed
