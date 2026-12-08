"""PCIe link retraining orchestration simulator.

Models a PCIe fabric where a link may retrain from x16 to x8, devices may
disappear briefly, SR-IOV virtual functions carry I/O queues, and an
orchestrator must isolate the fabric before re-enumeration and rebuild state
afterwards without ever issuing I/O against stale BAR mappings.
"""

from .clock import VirtualClock
from .devices import NVMeDevice, PcieDevice, SRIOVPhysicalFunction, VirtualFunction
from .ioengine import IOEngine, IORequest, RequestState
from .link import PcieLink, LinkState
from .metrics import Metrics
from .orchestrator import Orchestrator, OrchestratorState
from .topology import Topology

__all__ = [
    "VirtualClock",
    "PcieDevice",
    "NVMeDevice",
    "SRIOVPhysicalFunction",
    "VirtualFunction",
    "IOEngine",
    "IORequest",
    "RequestState",
    "PcieLink",
    "LinkState",
    "Metrics",
    "Orchestrator",
    "OrchestratorState",
    "Topology",
]
