"""Core data models for the health checker."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class DeviceKind(str, Enum):
    """How a block device is wired up / what technology it uses."""

    NVME = "NVMe"
    SSD = "SSD"
    HDD = "HDD"
    USB = "USB"
    UNKNOWN = "Unknown"


class Status(str, Enum):
    """Overall verdict for a device."""

    OK = "OK"
    UNKNOWN = "UNKNOWN"
    WARNING = "WARNING"
    CRITICAL = "CRITICAL"

    @property
    def rank(self) -> int:
        """Sort key: higher means more severe."""
        return list(Status).index(self)


class Severity(str, Enum):
    """Severity attached to an individual finding."""

    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


@dataclass(slots=True)
class Finding:
    severity: Severity
    message: str


@dataclass(slots=True)
class Device:
    """A discovered block device."""

    name: str
    path: str
    kind: DeviceKind
    size_bytes: int | None = None
    model: str | None = None
    serial: str | None = None
    transport: str | None = None
    rotational: bool | None = None
    mountpoints: list[str] = field(default_factory=list)
    removable: bool | None = None


@dataclass(slots=True)
class SmartInfo:
    """Normalised SMART/health readout, whatever the underlying protocol."""

    available: bool = False
    protocol: str | None = None
    error: str | None = None
    exit_status: int = 0
    smart_passed: bool | None = None

    temperature_c: int | None = None
    power_on_hours: int | None = None
    power_cycles: int | None = None

    # NVMe specific
    critical_warning: int | None = None
    percentage_used: int | None = None
    available_spare: int | None = None
    spare_threshold: int | None = None
    media_errors: int | None = None
    unsafe_shutdowns: int | None = None

    # ATA / SATA specific
    reallocated_sectors: int | None = None
    current_pending_sectors: int | None = None
    offline_uncorrectable: int | None = None
    udma_crc_errors: int | None = None
    reported_uncorrect: int | None = None
    ssd_life_left: int | None = None

    # Raw smartctl JSON, kept for --json passthrough and debugging.
    raw: dict | None = None


@dataclass(slots=True)
class HealthReport:
    """The scored verdict for one device."""

    device: Device
    smart: SmartInfo
    score: int | None
    status: Status
    findings: list[Finding] = field(default_factory=list)
