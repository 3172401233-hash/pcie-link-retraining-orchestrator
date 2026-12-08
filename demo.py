"""Runnable demonstration of the PCIe recovery orchestrator.

Usage: python3 demo.py
"""

from tests.fixtures import build_fabric


def banner(title):
    print("\n" + "=" * 64)
    print(title)
    print("=" * 64)


def scenario_link_retrain():
    banner("Scenario 1: x16 link retrains to x8")
    fabric = build_fabric(retrain_ms=800)
    orch = fabric["orch"]
    io = fabric["io"]

    for _ in range(16):
        io.submit(fabric["nvme"], fabric["nvme"].bar.base)
    orch.trigger_link_fault(target_width=8)
    for _ in range(8):
        io.submit(fabric["nvme"], fabric["nvme"].bar.base)
    orch.run()

    metrics = fabric["metrics"]
    print("final state      :", orch.state.value)
    print("link width       : x%d -> x%d" % (
        fabric["link"].original_width, fabric["link"].width))
    print("I/O completed    : %d/%d (errors=%d)" % (
        io.completed, io.submitted, metrics.total_io_errors))
    print("recovery time    : %d ms (budget 5000 ms)"
          % metrics.recovery_time_ms)
    print("throughput ratio : %.1f%% (required >= 90%%)"
          % (orch.throughput_ratio() * 100))


def scenario_transient_disappearance():
    banner("Scenario 2: NVMe device vanishes for 1200 ms")
    fabric = build_fabric()
    orch = fabric["orch"]
    io = fabric["io"]

    orch.trigger_transient_disappearance(fabric["nvme"], away_ms=1200)
    for _ in range(6):
        io.submit(fabric["nvme"], fabric["nvme"].bar.base)
    orch.run()

    print("final state      :", orch.state.value)
    print("device state     :", fabric["nvme"].state.value)
    print("permanent losses :", fabric["metrics"].permanent_failures)
    print("frozen I/O left  :", io.frozen_count(),
          "(errors=%d)" % io.error_count())


def scenario_permanent_loss():
    banner("Scenario 3: device never returns after the grace window")
    fabric = build_fabric()
    orch = fabric["orch"]
    orch.trigger_permanent_loss(fabric["nvme"])
    orch.run()

    print("final state      :", orch.state.value)
    print("nvme state       :", fabric["nvme"].state.value)
    print("healthy PF state :", fabric["pf"].state.value)
    print("permanent losses :", fabric["metrics"].permanent_failures)
    print("recovery time    : %d ms" % fabric["metrics"].recovery_time_ms)


if __name__ == "__main__":
    scenario_link_retrain()
    scenario_transient_disappearance()
    scenario_permanent_loss()
