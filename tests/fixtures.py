"""Shared fabric construction helpers for the test suite."""

from pcie_orchestrator import (
    IOEngine,
    Metrics,
    NVMeDevice,
    Orchestrator,
    PcieLink,
    SRIOVPhysicalFunction,
    Topology,
    VirtualClock,
)
from pcie_orchestrator.devices import DeviceIdentity


def build_fabric(retrain_ms=800, vf_count=4):
    clock = VirtualClock()
    link = PcieLink(clock, width=16, gen=4, retrain_ms=retrain_ms)
    topology = Topology(clock)

    nvme = NVMeDevice(
        bdf="0000:3d:00.0",
        identity=DeviceIdentity(
            serial="NVME-SN-0001",
            vendor_id=0x144D,
            device_id=0xA808,
            subsystem_id=0x0001,
        ),
        clock=clock,
        bar_base=0xE0000000,
    )
    pf = SRIOVPhysicalFunction(
        bdf="0000:5e:00.0",
        identity=DeviceIdentity(
            serial="SRIOV-SN-0002",
            vendor_id=0x15B3,
            device_id=0x100E,
            subsystem_id=0x0002,
        ),
        clock=clock,
        bar_base=0xE1000000,
        vf_count=vf_count,
        vf_bar_base=0xE2000000,
    )
    topology.register(nvme)
    topology.register(pf)

    io_engine = IOEngine(clock)
    metrics = Metrics()
    orchestrator = Orchestrator(
        clock, link, topology, io_engine, metrics
    )
    return {
        "clock": clock,
        "link": link,
        "topology": topology,
        "io": io_engine,
        "metrics": metrics,
        "orch": orchestrator,
        "nvme": nvme,
        "pf": pf,
    }
