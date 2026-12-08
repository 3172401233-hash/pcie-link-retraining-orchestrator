import unittest

from pcie_orchestrator import VirtualClock
from pcie_orchestrator.devices import DeviceIdentity, NVMeDevice, PcieDevice
from pcie_orchestrator.exceptions import (
    DeviceIsolatedError,
    DeviceOfflineError,
    StaleBARAccessError,
)
from pcie_orchestrator.states import DeviceState


def make_device(bdf="0000:01:00.0", base=0xE0000000):
    clock = VirtualClock()
    identity = DeviceIdentity("SN-1", 0x1234, 0x5678, 0x0001)
    return clock, PcieDevice(bdf, identity, clock, bar_base=base)


class BarGenerationTest(unittest.TestCase):
    def test_io_accepted_against_current_bar(self):
        _, device = make_device()
        device.accept_io(0xE0000010, device.bar_generation)

    def test_stale_bar_generation_rejected_after_reenumeration(self):
        _, device = make_device()
        old_generation = device.bar_generation
        device.isolate()
        device.begin_reenumeration()
        device.reenumerate()
        with self.assertRaises(StaleBARAccessError):
            device.accept_io(0xE0000010, old_generation)

    def test_address_outside_bar_rejected(self):
        _, device = make_device()
        with self.assertRaises(StaleBARAccessError):
            device.accept_io(0xF0000000, device.bar_generation)

    def test_remap_bumps_generation_and_window(self):
        _, device = make_device()
        old_generation = device.bar_generation
        device.remap_bar(0xE3000000)
        self.assertEqual(device.bar.base, 0xE3000000)
        self.assertNotEqual(device.bar_generation, old_generation)
        with self.assertRaises(StaleBARAccessError):
            device.accept_io(0xE0000010, old_generation)
        device.accept_io(0xE3000010, device.bar_generation)


class DeviceLifecycleTest(unittest.TestCase):
    def test_isolation_blocks_io_without_destroying_device(self):
        _, device = make_device()
        device.isolate()
        self.assertEqual(device.state, DeviceState.ISOLATED)
        with self.assertRaises(DeviceIsolatedError):
            device.accept_io(0xE0000010, device.bar_generation)

    def test_offline_blocks_io(self):
        _, device = make_device()
        device.disappear()
        self.assertFalse(device.present)
        with self.assertRaises(DeviceOfflineError):
            device.accept_io(0xE0000010, device.bar_generation)

    def test_reappear_marks_present_but_stays_isolated(self):
        _, device = make_device()
        device.disappear()
        device.reappear()
        self.assertTrue(device.present)
        self.assertEqual(device.state, DeviceState.ISOLATED)

    def test_identity_match_survives_bdf_change(self):
        clock = VirtualClock()
        identity = DeviceIdentity("SN-1", 0x1234, 0x5678, 0x0001)
        original = NVMeDevice("0000:01:00.0", identity, clock)
        rescanned = NVMeDevice("0000:02:00.0", identity, clock)
        self.assertTrue(original.matches(rescanned))
        self.assertNotEqual(original.bdf, rescanned.bdf)


if __name__ == "__main__":
    unittest.main()
