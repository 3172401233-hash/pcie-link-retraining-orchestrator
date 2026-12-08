"""Shared enumerations for devices, links and the orchestrator."""

import enum


class DeviceState(enum.Enum):
    ONLINE = "online"
    ISOLATED = "isolated"
    OFFLINE = "offline"
    REENUMERATING = "reenumerating"
    FAILED = "failed"


class LinkState(enum.Enum):
    L0 = "L0"
    DOWN = "down"
    RETRAINING = "retraining"


class OrchestratorState(enum.Enum):
    HEALTHY = "healthy"
    DETECTED = "detected"
    ISOLATING = "isolating"
    WAITING_RETRAIN = "waiting_retrain"
    REENUMERATING = "reenumerating"
    RECOVERING = "recovering"
    RECOVERED = "recovered"
    DEGRADED = "degraded"


class RequestState(enum.Enum):
    QUEUED = "queued"
    IN_FLIGHT = "in_flight"
    FROZEN = "frozen"
    COMPLETED = "completed"
    REJECTED = "rejected"


class IOErrorKind(enum.Enum):
    STALE_BAR = "stale_bar"
    ISOLATED_DEVICE = "isolated_device"
    OFFLINE_DEVICE = "offline_device"
    QUEUE_DIRTY = "queue_dirty"
