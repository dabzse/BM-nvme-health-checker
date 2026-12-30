"""One-shot scanning: discovery + SMART + assessment, frontend agnostic."""

from __future__ import annotations

from collections.abc import Callable

from .discovery import discover_devices
from .health import assess
from .models import Device, HealthReport, SmartInfo
from .smart import read_smart


def collect_reports(
    *,
    use_smart: bool = True,
    include_loops: bool = False,
    device_type: str | None = None,
    selector: Callable[[list[Device]], list[Device]] | None = None,
) -> list[HealthReport]:
    """Discover devices and return scored reports, worst condition first."""
    devices = discover_devices(include_loops=include_loops)
    if selector is not None:
        devices = selector(devices)

    reports: list[HealthReport] = []
    for device in devices:
        if use_smart:
            smart = read_smart(device, type_hint=device_type)
        else:
            smart = SmartInfo(available=False, error="SMART query skipped")
        reports.append(assess(device, smart))

    reports.sort(key=lambda report: (-report.status.rank, report.device.path))
    return reports
