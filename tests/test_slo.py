import unittest

from pcie_orchestrator import OrchestratorState
from pcie_orchestrator.exceptions import (
    RecoveryTimeoutError,
    StaleBARAccessError,
)
from pcie_orchestrator.states import DeviceState, IOErrorKind
from tests.fixtures import build_fabric


class SLOBudgetTest(unittest.TestCase):
    def test_every_stage_sums_inside_five_seconds(self):
        fabric = build_fabric(retrain_ms=2000)
        orch = fabric["orch"]
        orch.trigger_link_fault(target_width=8)
        orch.run()
        total = sum(stage.duration_ms for stage in fabric["metrics"].stages)
        self.assertLessEqual(total, 5000)
        self.assertLessEqual(fabric["metrics"].recovery_time_ms, 5000)

    def test_zero_io_error_budget_holds_under_continuous_load(self):
        fabric = build_fabric()
        orch = fabric["orch"]
        io = fabric["io"]
        nvme = fabric["nvme"]
        pf = fabric["pf"]

        orch.trigger_link_fault(target_width=8)
        # Hammer every function throughout the whole recovery window.
        for tick in range(0, 4000, 100):
            fabric["clock"].schedule(
                tick, lambda: io.submit(nvme, nvme.bar.base)
            )
            for vf in pf.iter_vfs():
                fabric["clock"].schedule(
                    tick, lambda vf=vf: io.submit(vf, vf.bar.base)
                )
        orch.run()

        self.assertEqual(io.error_count(), 0)
        self.assertEqual(io.frozen_count(), 0)
        self.assertEqual(io.completed, io.submitted)


class StaleBarEndToEndTest(unittest.TestCase):
    def test_old_bar_address_cannot_reach_reenumerated_device(self):
        fabric = build_fabric()
        orch = fabric["orch"]
        nvme = fabric["nvme"]
        old_base = nvme.bar.base
        old_generation = nvme.bar_generation

        orch.trigger_link_fault(target_width=8)
        orch.run()

        self.assertNotEqual(nvme.bar.base, old_base)
        with self.assertRaises(StaleBARAccessError):
            nvme.accept_io(old_base + 0x10, old_generation)
        self.assertEqual(
            fabric["io"].error_count(IOErrorKind.STALE_BAR), 0
        )


class SRIOVRecoveryTest(unittest.TestCase):
    def test_all_vfs_rebuild_queues_and_resume(self):
        fabric = build_fabric(vf_count=8)
        orch = fabric["orch"]
        pf = fabric["pf"]
        io = fabric["io"]

        for vf in pf.iter_vfs():
            io.submit(vf, vf.bar.base)
        orch.trigger_link_fault(target_width=8)
        orch.run()

        self.assertEqual(orch.state, OrchestratorState.RECOVERED)
        self.assertTrue(pf.all_vfs_online())
        for vf in pf.iter_vfs():
            self.assertEqual(vf.state, DeviceState.ONLINE)
            self.assertTrue(vf.queue_bound)
            self.assertGreater(vf.bar_generation, 1)
        self.assertEqual(io.frozen_count(), 0)


class ThroughputModelTest(unittest.TestCase):
    def test_x8_with_tuned_queues_exceeds_ninety_percent(self):
        fabric = build_fabric()
        orch = fabric["orch"]
        orch.trigger_link_fault(target_width=8)
        orch.run()
        self.assertGreaterEqual(orch.throughput_ratio(), 0.90)

    def test_untuned_queues_stay_below_target(self):
        from pcie_orchestrator.metrics import ThroughputModel
        tuned = ThroughputModel.sequential_mbps(8, 16, True)
        untuned = ThroughputModel.sequential_mbps(8, 16, False)
        self.assertGreaterEqual(tuned / 16 / ThroughputModel.BASE_MBPS_PER_LANE,
                                0.90)
        self.assertLess(
            untuned / (16 * ThroughputModel.BASE_MBPS_PER_LANE), 0.90
        )


class CombinedFaultTest(unittest.TestCase):
    def test_link_retrain_plus_simultaneous_transient_vanish(self):
        fabric = build_fabric(retrain_ms=1500)
        orch = fabric["orch"]
        io = fabric["io"]
        nvme = fabric["nvme"]

        orch.trigger_link_fault(target_width=8)
        # A second fault inside the same isolation window.
        fabric["topology"].transient_disappear(nvme, duration_ms=700)
        for _ in range(10):
            io.submit(nvme, nvme.bar.base)
        orch.run()

        self.assertEqual(orch.state, OrchestratorState.RECOVERED)
        self.assertEqual(nvme.state, DeviceState.ONLINE)
        self.assertEqual(io.error_count(), 0)
        self.assertEqual(io.frozen_count(), 0)
        self.assertEqual(io.completed, io.submitted)
        self.assertLessEqual(fabric["metrics"].recovery_time_ms, 5000)


if __name__ == "__main__":
    unittest.main()
