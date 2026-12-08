"""Typed errors raised by the simulated PCIe fabric."""


class PcieSimulatorError(Exception):
    """Base class for all simulator errors."""


class StaleBARAccessError(PcieSimulatorError):
    """Raised when I/O targets a BAR window that was invalidated."""


class DeviceIsolatedError(PcieSimulatorError):
    """Raised when I/O reaches a device while it is in isolation."""


class DeviceOfflineError(PcieSimulatorError):
    """Raised when I/O reaches a device that has disappeared."""


class DirtyQueueError(PcieSimulatorError):
    """Raised when a re-enabled VF still references a torn-down queue."""


class RecoveryTimeoutError(PcieSimulatorError):
    """Raised when the recovery sequence exceeds its deadline."""
