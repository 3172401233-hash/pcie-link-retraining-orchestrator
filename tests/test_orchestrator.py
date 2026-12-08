import unittest

from pcie_orchestrator import OrchestratorState
from pcie_orchestrator.states import DeviceState, IOErrorKind
from tests.fixtures import build_fabric


RECOVERY_BUDGET_MS = 5000


class LinkRetrainRecoveryTest(unittest.TestCase):
    def test_x16_to_x8_full_recovery_meets_every_slo(self):
        fabric = build_fabric(retrain_ms=800)
        orch = fabric["orch"]
        io = fabric["io"]
        nvme = fabric["nvme"]
        pf = fabric["pf"]

        # Baseline traffic before the fault.
        for _ in range(16):
            io.submit(nvme, nvme.bar.base + 0x100)
        for vf in pf.iter_vfs():
            io.submit(vf, vf.bar.base + 0x10)

        orch.trigger_link_fault(target_width=8, isolate_immediately=True)

        # Devices are quiesced; traffic must freeze instead of erroring.
        for _ in range(8):
            io.submit(nvme, nvme.bar.base + 0x200)
        self.assertGreaterEqual(io.ever_frozen, 8)

        orch.run()

        self.assertEqual(orch.state, OrchestratorState.RECOVERED)
        self.assertEqual(fabric["link"].width, 8)
        self.assertEqual(nvme.state, DeviceState.ONLINE)
        self.assertTrue(pf.all_vfs_online())

        # SLO 1: zero I/O errors, every frozen request eventually completed.
        self.assertEqual(io.error_count(), 0)
        io.assert_no_rejected_io()
        self.assertEqual(io.frozen_count(), 0)
        self.assertEqual(io.completed, io.submitted)
        # The eight requests issued mid-isolation were frozen, not errored.
        self.assertGreaterEqual(fabric["metrics"].requests_frozen, 8)

        # SLO 2: recovery within 5 seconds.
        self.assertLessEqual(
            fabric["metrics"].recovery_time_ms, RECOVERY_BUDGET_MS
        )

        # SLO 3: sequential throughput >= 90% of pre-fault baseline.
        self.assertGreaterEqual(orch.throughput_ratio(), 0.90)

        # Queues were rebuilt and stale BAR generations were invalidated.
        self.assertGreaterEqual(fabric["metrics"].queues_rebuilt, 2)
        self.assertGreater(nvme.bar_generation, 1)

    def test_recovery_completes_inside_budget_with_slow_link(self):
        fabric = build_fabric(retrain_ms=2000)
        orch = fabric["orch"]
        orch.trigger_link_fault(target_width=8)
        orch.run()
        self.assertEqual(orch.state, OrchestratorState.RECOVERED)
        self.assertLessEqual(
            fabric["metrics"].recovery_time_ms, RECOVERY_BUDGET_MS
        )


class TransientDisappearanceTest(unittest.TestCase):
    def test_brief_vanish_is_not_classified_as_permanent(self):
        fabric = build_fabric()
        orch = fabric["orch"]
        nvme = fabric["nvme"]

        orch.trigger_transient_disappearance(nvme, away_ms=1200)
        orch.run()

        self.assertEqual(orch.state, OrchestratorState.RECOVERED)
        self.assertEqual(orch.permanent_missing(), [])
        self.assertEqual(nvme.state, DeviceState.ONLINE)
        self.assertEqual(nvme.disappear_count, 1)
        self.assertEqual(fabric["metrics"].permanent_failures, 0)
        self.assertEqual(fabric["metrics"].transient_events, 1)

    def test_io_during_disappearance_freezes_and_replays(self):
        fabric = build_fabric()
        orch = fabric["orch"]
        io = fabric["io"]
        nvme = fabric["nvme"]

        orch.trigger_transient_disappearance(nvme, away_ms=900)
        for _ in range(6):
            io.submit(nvme, nvme.bar.base)
        orch.run()

        self.assertEqual(io.error_count(), 0)
        self.assertEqual(io.frozen_count(), 0)
        self.assertEqual(io.completed, 6)


class PermanentLossTest(unittest.TestCase):
    def test_device_absent_past_grace_window_is_marked_failed(self):
        fabric = build_fabric()
        orch = fabric["orch"]
        nvme = fabric["nvme"]

        orch.trigger_permanent_loss(nvme)
        orch.run()

        self.assertEqual(orch.state, OrchestratorState.DEGRADED)
        self.assertEqual(len(orch.permanent_missing()), 1)
        self.assertEqual(nvme.state, DeviceState.FAILED)
        self.assertEqual(fabric["metrics"].permanent_failures, 1)
        # The healthy SR-IOV PF still recovers.
        pf = fabric["pf"]
        self.assertEqual(pf.state, DeviceState.ONLINE)
        self.assertTrue(pf.all_vfs_online())

    def test_transient_inside_grace_and_permanent_elsewhere_coexist(self):
        fabric = build_fabric()
        orch = fabric["orch"]
        nvme = fabric["nvme"]
        pf = fabric["pf"]

        orch.trigger_permanent_loss(nvme)
        # PF blips briefly inside the same recovery window.
        fabric["topology"].transient_disappear(pf, duration_ms=600)
        orch.run()

        self.assertEqual(orch.state, OrchestratorState.DEGRADED)
        self.assertEqual(nvme.state, DeviceState.FAILED)
        self.assertEqual(pf.state, DeviceState.ONLINE)
        self.assertEqual(fabric["metrics"].permanent_failures, 1)


class StaleBarProtectionTest(unittest.TestCase):
    def test_no_io_ever_hits_stale_bar_window(self):
        fabric = build_fabric()
        orch = fabric["orch"]
        io = fabric["io"]
        nvme = fabric["nvme"]
        old_base = nvme.bar.base

        orch.trigger_link_fault(target_width=8)
        for _ in range(10):
            io.submit(nvme, old_base)
        orch.run()

        # BAR was remapped; every request completed against the new window.
        self.assertNotEqual(nvme.bar.base, old_base)
        self.assertEqual(
            io.error_count(IOErrorKind.STALE_BAR), 0
        )
        for request in io.requests():
            if request.device is nvme and request.attempts > 1:
                self.assertEqual(
                    request.bar_generation, nvme.bar_generation
                )
                self.assertEqual(request.address, nvme.bar.base)


if __name__ == "__main__":
    unittest.main()
