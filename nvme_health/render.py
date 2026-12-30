"""Rendering helpers: tables, per-device detail views and JSON output."""

from __future__ import annotations

import json
from collections import Counter

from .models import Device, HealthReport, Status

_RESET = "\033[0m"
_STATUS_COLOR = {
    Status.OK: "\033[32m",        # green
    Status.WARNING: "\033[33m",   # yellow
    Status.CRITICAL: "\033[31m",  # red
    Status.UNKNOWN: "\033[2m",    # dim
}
_SEVERITY_MARK = {"info": "-", "warning": "!", "critical": "!!"}


class Colorizer:
    """Small ANSI helper that can be switched off for pipes / ``--no-color``."""

    def __init__(self, enabled: bool = True) -> None:
        self.enabled = enabled

    def paint(self, text: str, key) -> str:
        if not self.enabled:
            return text
        code = _STATUS_COLOR.get(key) if isinstance(key, Status) else key
        return f"{code}{text}{_RESET}" if code else text

    def summary(self, reports: list[HealthReport]) -> str:
        total = len(reports)
        head = f"{total} device{'s' if total != 1 else ''} checked"
        counts = Counter(report.status for report in reports)
        parts = [
            self.paint(f"{counts[status]} {status.value}", status)
            for status in (Status.OK, Status.WARNING, Status.CRITICAL, Status.UNKNOWN)
            if counts[status]
        ]
        return f"{head}: " + ", ".join(parts) if parts else head


def format_size(size: int | None) -> str:
    if not size:
        return "-"
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB", "PB"):
        if value < 1024 or unit == "PB":
            return f"{int(value)} B" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} PB"


def format_temp(celsius: int | None) -> str:
    return f"{celsius}\u00b0C" if celsius is not None else "-"


def health_text(report: HealthReport) -> str:
    return "n/a" if report.score is None else f"{report.score}%"


def _render_table(headers: list[str], rows: list[list[tuple]], color: Colorizer) -> str:
    widths = [len(header) for header in headers]
    for row in rows:
        for index, (text, _key) in enumerate(row):
            widths[index] = max(widths[index], len(text))

    header_line = "  ".join(h.ljust(widths[i]) for i, h in enumerate(headers)).rstrip()
    rule_line = "  ".join("-" * width for width in widths).rstrip()
    lines = [header_line, rule_line]

    for row in rows:
        cells = []
        for index, (text, key) in enumerate(row):
            cells.append(color.paint(text.ljust(widths[index]), key))
        lines.append("  ".join(cells).rstrip())
    return "\n".join(lines)


def render_reports_table(reports: list[HealthReport], color: Colorizer) -> str:
    headers = ["DEVICE", "TYPE", "MODEL", "SIZE", "TEMP", "HEALTH", "STATUS"]
    rows = []
    for report in reports:
        device = report.device
        rows.append(
            [
                (device.path, None),
                (device.kind.value, None),
                ((device.model or "-")[:28], None),
                (format_size(device.size_bytes), None),
                (format_temp(report.smart.temperature_c), None),
                (health_text(report), report.status),
                (report.status.value, report.status),
            ]
        )
    return _render_table(headers, rows, color)


def render_devices_table(devices: list[Device], color: Colorizer) -> str:
    headers = ["DEVICE", "TYPE", "SIZE", "TRANSPORT", "MODEL", "MOUNTPOINTS"]
    rows = []
    for device in devices:
        rows.append(
            [
                (device.path, None),
                (device.kind.value, None),
                (format_size(device.size_bytes), None),
                (device.transport or "-", None),
                ((device.model or "-")[:28], None),
                (", ".join(device.mountpoints) or "-", None),
            ]
        )
    return _render_table(headers, rows, color)


def _tri_state(value: bool | None) -> str:
    if value is True:
        return "PASSED"
    if value is False:
        return "FAILED"
    return "-"


def _add_smart_detail_lines(smart, add) -> None:
    add("Protocol", smart.protocol or "-")
    add("Temperature", format_temp(smart.temperature_c))
    add("Power-on", f"{smart.power_on_hours} h" if smart.power_on_hours is not None else "-")
    add("SMART health", _tri_state(smart.smart_passed))
    if smart.percentage_used is not None:
        add("Endurance used", f"{smart.percentage_used} %")
    if smart.available_spare is not None:
        spare = f"{smart.available_spare} %"
        if smart.spare_threshold is not None:
            spare += f" (threshold {smart.spare_threshold} %)"
        add("Spare", spare)
    if smart.media_errors is not None:
        add("Media errors", str(smart.media_errors))
    if smart.ssd_life_left is not None:
        add("Life left", f"{smart.ssd_life_left} %")
    for label, value in (
        ("Reallocated", smart.reallocated_sectors),
        ("Pending sect.", smart.current_pending_sectors),
        ("Uncorrectable", smart.offline_uncorrectable),
        ("CRC errors", smart.udma_crc_errors),
    ):
        if value:
            add(label, str(value))


def render_detail(report: HealthReport, color: Colorizer) -> str:
    device = report.device
    smart = report.smart
    lines = [color.paint(f"{device.path}  [{device.kind.value}]", report.status)]

    def add(label: str, value: str) -> None:
        lines.append(f"  {label:<15}{value}")

    add("Model", device.model or "-")
    add("Serial", device.serial or "-")
    add("Size", format_size(device.size_bytes))
    add("Transport", device.transport or "-")
    add("Mountpoints", ", ".join(device.mountpoints) or "-")

    if smart.available:
        _add_smart_detail_lines(smart, add)
    else:
        add("SMART", smart.error or "unavailable")

    add("Health", color.paint(health_text(report), report.status) + f"  ({report.status.value})")

    if report.findings:
        lines.append("  Findings:")
        for finding in report.findings:
            mark = _SEVERITY_MARK.get(finding.severity.value, "-")
            lines.append(f"    {mark} {finding.message}")
    return "\n".join(lines)


def _report_dict(report: HealthReport) -> dict:
    device = report.device
    smart = report.smart
    return {
        "device": device.path,
        "name": device.name,
        "kind": device.kind.value,
        "model": device.model,
        "serial": device.serial,
        "size_bytes": device.size_bytes,
        "transport": device.transport,
        "mountpoints": device.mountpoints,
        "status": report.status.value,
        "score": report.score,
        "smart": {
            "available": smart.available,
            "protocol": smart.protocol,
            "error": smart.error,
            "smart_passed": smart.smart_passed,
            "temperature_c": smart.temperature_c,
            "power_on_hours": smart.power_on_hours,
            "percentage_used": smart.percentage_used,
            "available_spare": smart.available_spare,
            "spare_threshold": smart.spare_threshold,
            "critical_warning": smart.critical_warning,
            "media_errors": smart.media_errors,
            "reallocated_sectors": smart.reallocated_sectors,
            "current_pending_sectors": smart.current_pending_sectors,
            "offline_uncorrectable": smart.offline_uncorrectable,
            "udma_crc_errors": smart.udma_crc_errors,
        },
        "findings": [
            {"severity": finding.severity.value, "message": finding.message}
            for finding in report.findings
        ],
    }


def reports_to_json(reports: list[HealthReport]) -> str:
    return json.dumps({"devices": [_report_dict(report) for report in reports]}, indent=2)
