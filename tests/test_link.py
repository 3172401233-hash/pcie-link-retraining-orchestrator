import unittest

from pcie_orchestrator import PcieLink, VirtualClock
from pcie_orchestrator.states import LinkState


class LinkRetrainingTest(unittest.TestCase):
    def test_width_degrades_to_x8_after_retrain(self):
        clock = VirtualClock()
        link = PcieLink(clock, width=16, retrain_ms=800)
        events = []
        link.add_listener(lambda event, snap: events.append(event))

        link.inject_retrain(target_width=8)
        self.assertEqual(link.state, LinkState.DOWN)
        self.assertEqual(link.width, 0)

        clock.advance_to(799)
        self.assertEqual(link.state, LinkState.DOWN)

        clock.advance_to(800)
        self.assertEqual(link.state, LinkState.L0)
        self.assertEqual(link.width, 8)
        self.assertTrue(link.degraded)
        self.assertEqual(events, ["link_down", "retraining", "link_up"])

    def test_default_degradation_halves_width(self):
        clock = VirtualClock()
        link = PcieLink(clock, width=16, retrain_ms=100)
        link.inject_retrain()
        clock.run_until_idle()
        self.assertEqual(link.width, 8)

    def test_cannot_retrain_twice_concurrently(self):
        clock = VirtualClock()
        link = PcieLink(clock, retrain_ms=100)
        link.inject_retrain()
        with self.assertRaises(RuntimeError):
            link.inject_retrain()

    def test_usable_only_at_l0(self):
        clock = VirtualClock()
        link = PcieLink(clock, retrain_ms=100)
        self.assertTrue(link.is_usable())
        link.inject_retrain()
        self.assertFalse(link.is_usable())
        clock.run_until_idle()
        self.assertTrue(link.is_usable())


if __name__ == "__main__":
    unittest.main()
