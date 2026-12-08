import unittest

from pcie_orchestrator import VirtualClock
from pcie_orchestrator.devices import DeviceIdentity, SRIOVPhysicalFunction
from pcie_orchestrator.exceptions import DirtyQueueError
from pcie_orchestrator.ioengine import IOEngine
from pcie_orchestrator.states import DeviceState


def make_pf(vf_count=4):
    clock = VirtualClock()
    identity = DeviceIdentity("PF-SN", 0x15B3, 0x100E, 0x0002)
    pf = SRIOVPhysicalFunction(
        "0000:5e:00.0", identity, clock, vf_count=vf_count
    )
    return clock, pf


class SRIOVQueueTest(unittest.TestCase):
    def test_disabling_vfs_unbinds_queues(self):
        _, pf = make_pf()
        pf.disable_vfs()
        self.assertFalse(pf.vfs_enabled)
        for vf in pf.iter_vfs():
            self.assertFalse(vf.enabled)
            self.assertFalse(vf.queue_bound)
            self.assertEqual(vf.state, DeviceState.ISOLATED)

    def test_rebuild_bumps_queue_generation_and_rebinds(self):
        _, pf = make_pf()
        pf.disable_vfs()
        pf.teardown_queues()
        old_generation = pf.queue_generation
        pf.rebuild_queues()
        pf.enable_vfs()
        self.assertGreater(pf.queue_generation, old_generation)
        self.assertTrue(pf.all_vfs_online())

    def test_dirty_queue_detected_when_vfs_disabled(self):
        _, pf = make_pf()
        io = IOEngine(VirtualClock())
        pf.disable_vfs()
        # Simulate a VF that incorrectly retained its old queue binding.
        pf.vfs[0].queue_bound = True
        with self.assertRaises(DirtyQueueError):
            io.verify_queue_generation(pf)

    def test_clean_teardown_passes_queue_generation_check(self):
        _, pf = make_pf()
        io = IOEngine(VirtualClock())
        pf.disable_vfs()
        pf.teardown_queues()
        io.verify_queue_generation(pf)


if __name__ == "__main__":
    unittest.main()
