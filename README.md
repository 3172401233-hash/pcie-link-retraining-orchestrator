# pcie-link-retraining-orchestrator

Coordinate PCIe link retraining, device recovery, and SR-IOV state.

## Problem

When a PCIe link retrains from x16 to x8 the fabric bandwidth comes back, but
the software stack keeps stale topology state: SR-IOV queues and NVMe
controllers still reference the old BAR windows, and devices that briefly
vanish from the bus must not be treated as permanently failed. The
orchestrator must:

1. isolate every affected device **before** re-enumeration starts;
2. never issue I/O against a stale BAR address;
3. tear down and rebuild SR-IOV / NVMe queues after re-enumeration;
4. distinguish a transient disappearance from a permanent slot loss;
5. meet the service objectives:
   - zero I/O errors during recovery,
   - total recovery within 5 seconds,
   - sequential throughput restored to at least 90% of the pre-fault rate.

## Layout

| Module | Responsibility |
| --- | --- |
| `pcie_orchestrator/clock.py` | Deterministic virtual clock and timer heap |
| `pcie_orchestrator/link.py` | Link width/state machine, x16 -> x8 retrain |
| `pcie_orchestrator/devices.py` | PCIe function, NVMe controller, SR-IOV PF/VF with BAR generations |
| `pcie_orchestrator/topology.py` | Presence tracking, transient disappearance, identity-based re-enumeration |
| `pcie_orchestrator/ioengine.py` | Request lifecycle, freeze/replay, stale BAR rebinding |
| `pcie_orchestrator/metrics.py` | Stage timing, error counters, throughput model, SLO checks |
| `pcie_orchestrator/orchestrator.py` | Recovery state machine and grace-window policy |
| `tests/` | 34 `unittest` cases across link, devices, SR-IOV, I/O and end-to-end SLOs |

## Recovery state machine

```
HEALTHY -> DETECTED -> ISOLATING -> WAITING_RETRAIN
        -> REENUMERATING -> RECOVERING -> RECOVERED | DEGRADED
```

Stage budget (default link retrain = 800 ms):

| Stage | Budget | What happens |
| --- | --- | --- |
| isolate | 50 ms | Freeze in-flight I/O, disable VFs, tear down queues |
| retrain | link-defined | Wait for the link to return at the degraded width |
| re-enumerate | 350 ms + grace scans | Match devices by stable identity, allocate fresh BAR windows |
| rebuild | 450 ms | Rebuild NVMe/SR-IOV queue contexts and re-enable VFs |
| replay | 250 ms | Rebind frozen requests to the new BAR and reissue |

Measured end-to-end recovery is ~1.85 s; a permanent loss is only escalated
after the 4.2 s grace window and still completes inside the 5 s budget.

### Why stale-BAR I/O is impossible

Every `BARWindow` carries a monotonically increasing generation. Re-enumeration
and BAR remap both bump the generation. `PcieDevice.accept_io()` rejects any
request whose generation does not match the current window, and the I/O engine
rebinds frozen requests to the fresh window before replay instead of touching
the old address.

### Transient vs permanent failure

A disappearance schedules a reappear callback. Re-enumeration scans keep
waiting while a device is absent, up to a 4.2 s grace window. A device that
returns inside the window is recovered normally (`RECOVERED`); only an absence
that outlives the window is marked `FAILED` and the fabric finishes
`DEGRADED` while healthy devices still resume.

## Run

```bash
python3 -m unittest discover -s tests -v
python3 demo.py
```

The code targets Python 3.8.2: it uses only `dataclasses`, `enum`, `heapq`
and typing forms available in 3.8, with no third-party dependencies.
