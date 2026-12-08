import unittest

from pcie_orchestrator import IOEngine, VirtualClock
from pcie_orchestrator.devices import DeviceIdentity, NVMeDevice
from pcie_orchestrator.states import RequestState


class IOEngineTest(unittest.TestCase):
    def setUp(self):
        self.clock = VirtualClock()
        identity = DeviceIdentity("SN", 0x144D, 0xA808, 0x1)
        self.device = NVMeDevice("0000:3d:00.0", identity, self.clock)
        self.io = IOEngine(self.clock)

    def test_normal_request_completes(self):
        request = self.io.submit(self.device, self.device.bar.base)
        self.assertEqual(request.state, RequestState.COMPLETED)
        self.assertEqual(self.io.completed, 1)
        self.assertEqual(self.io.error_count(), 0)

    def test_request_to_isolated_device_is_frozen_not_errored(self):
        self.device.isolate()
        request = self.io.submit(self.device, self.device.bar.base)
        self.assertEqual(request.state, RequestState.FROZEN)
        self.assertEqual(self.io.frozen_count(), 1)
        self.assertEqual(self.io.error_count(), 0)

    def test_stale_buffers_rebound_before_replay(self):
        self.device.isolate()
        stale = self.io.submit(self.device, self.device.bar.base)
        self.assertEqual(stale.state, RequestState.FROZEN)
        # BAR gets remapped during re-enumeration.
        self.device.remap_bar(0xE3000000)
        rebound = self.io.rebind_stale_buffers()
        self.assertEqual(rebound, 1)
        self.assertEqual(self.io.frozen_count(), 1)
        self.assertEqual(stale.bar_generation, self.device.bar_generation)

    def test_replay_uses_fresh_bar_generation(self):
        self.device.isolate()
        request = self.io.submit(self.device, self.device.bar.base)
        self.device.begin_reenumeration()
        self.device.reenumerate()
        self.device.remap_bar(0xE3000000)

        # Replay rebinds the frozen request to the fresh BAR generation.
        replayed = self.io.replay_frozen()
        self.assertEqual(replayed, 1)
        self.assertEqual(request.state, RequestState.COMPLETED)
        self.assertEqual(request.bar_generation, self.device.bar_generation)
        self.assertEqual(request.address, self.device.bar.base)

    def test_rejected_io_assertion_fires(self):
        self.device.isolate()
        request = self.io.submit(self.device, self.device.bar.base)
        # Manually force a stale-BAR rejection path.
        request.state = RequestState.REJECTED
        with self.assertRaises(AssertionError):
            self.io.assert_no_rejected_io()


if __name__ == "__main__":
    unittest.main()
