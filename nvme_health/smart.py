"""
Thin wrapper around ``smartctl`` plus parsing of its JSON output.

Only ``smartctl`` (from smartmontools) is required.  It works for NVMe, SATA
SSD/HDD and most USB bridges; we simply try a couple of ``-d`` device types and
keep the first read that yields real data.
"""

from __future__ import annotations

import json
import shutil
import subprocess

from .models import Device, DeviceKind, SmartInfo

SMARTCTL = shutil.which("smartctl") or "smartctl"
_TIMEOUT_SECONDS = 30


def _to_int(value) -> int | None:
    if value is None or isinstance(value, bool):
        return int(value) if isinstance(value, bool) else None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return None
    return None


def _raw_value(raw) -> int | None:
    """ATA attributes carry the interesting number under ``raw.value``."""
    if isinstance(raw, dict):
        return _to_int(raw.get("value"))
    return _to_int(raw)


def _invoke(path: str, type_hint: str | None) -> tuple[int, dict | None, str]:
    args = [SMARTCTL, "-a", "-j", "--json=c"]
    if type_hint:
        args += ["-d", type_hint]
    args.append(path)
    try:
        proc = subprocess.run(
            args, capture_output=True, text=True, timeout=_TIMEOUT_SECONDS, check=False
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, None, str(exc)

    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        data = None
    return proc.returncode, data, proc.stderr


def _type_candidates(device: Device, override: str | None) -> list[str | None]:
    if override:
        return [override]
    if device.kind is DeviceKind.NVME:
        return ["nvme", None]
    if device.kind is DeviceKind.USB:
        return ["sat", "usbjmicron", "usbcypress", "usbsunplus", None]
    return [None]


def _parse_nvme_log(info: SmartInfo, nvme: dict) -> None:
    if not nvme:
        return
    info.protocol = info.protocol or "NVMe"
    info.critical_warning = _to_int(nvme.get("critical_warning"))
    if info.temperature_c is None:
        info.temperature_c = _to_int(nvme.get("temperature"))
    info.percentage_used = _to_int(nvme.get("percentage_used"))
    info.available_spare = _to_int(nvme.get("available_spare"))
    info.spare_threshold = _to_int(
        nvme.get("available_spare_threshold", nvme.get("spare_thresh"))
    )
    info.media_errors = _to_int(nvme.get("media_errors"))
    info.unsafe_shutdowns = _to_int(nvme.get("unsafe_shutdowns"))
    if info.power_on_hours is None:
        info.power_on_hours = _to_int(nvme.get("power_on_hours"))
    info.power_cycles = _to_int(nvme.get("power_cycles"))


def _extract_ata_temperature(by_id: dict[int, dict]) -> int | None:
    attribute = by_id.get(194)
    if not attribute:
        return None
    candidate = _raw_value(attribute.get("raw"))
    if candidate is not None and 0 < candidate < 200:
        return candidate
    return None


def _parse_ata_table(info: SmartInfo, table: list) -> None:
    by_id: dict[int, dict] = {}
    for attribute in table:
        attr_id = _to_int(attribute.get("id"))
        if attr_id is not None:
            by_id[attr_id] = attribute

    def raw_of(attr_id: int) -> int | None:
        attribute = by_id.get(attr_id)
        return _raw_value(attribute.get("raw")) if attribute else None

    info.reallocated_sectors = raw_of(5)
    info.reported_uncorrect = raw_of(187)
    info.current_pending_sectors = raw_of(197)
    info.offline_uncorrectable = raw_of(198)
    info.udma_crc_errors = raw_of(199)

    # 231/233/177 hold "% life remaining" as the normalised value.
    for attr_id in (231, 233, 177):
        attribute = by_id.get(attr_id)
        if attribute:
            info.ssd_life_left = _to_int(attribute.get("value"))
            break

    if info.temperature_c is None:
        info.temperature_c = _extract_ata_temperature(by_id)


def _extract_smartctl_errors(data: dict, smartctl_section: dict) -> str | None:
    messages = smartctl_section.get("messages") or data.get("messages") or []
    errors = [
        message.get("string")
        for message in messages
        if isinstance(message, dict)
        and message.get("severity") == "error"
        and message.get("string")
    ]
    return "; ".join(errors) if errors else None


def parse_smart(data: dict | None, exit_status: int = 0) -> SmartInfo:
    """Turn a ``smartctl -j`` document into a :class:`SmartInfo`."""
    info = SmartInfo(available=False, exit_status=exit_status)
    if not isinstance(data, dict):
        return info

    info.raw = data

    device = data.get("device") or {}
    info.protocol = device.get("protocol") or device.get("type")

    smart_status = data.get("smart_status") or {}
    if "passed" in smart_status:
        info.smart_passed = bool(smart_status.get("passed"))

    temperature = data.get("temperature") or {}
    info.temperature_c = _to_int(temperature.get("current"))

    power_on_time = data.get("power_on_time") or {}
    info.power_on_hours = _to_int(power_on_time.get("hours"))

    _parse_nvme_log(info, data.get("nvme_smart_health_information_log") or {})

    table = (data.get("ata_smart_attributes") or {}).get("table")
    if isinstance(table, list):
        _parse_ata_table(info, table)

    smartctl_section = data.get("smartctl") or {}
    error = _extract_smartctl_errors(data, smartctl_section)
    if error:
        info.error = error

    reported_status = smartctl_section.get("exit_status")
    if isinstance(reported_status, int):
        info.exit_status = reported_status

    info.available = any(
        key in data
        for key in (
            "smart_status",
            "nvme_smart_health_information_log",
            "ata_smart_attributes",
            "scsi_smart_attributes",
            "temperature",
            "power_on_time",
        )
    )
    return info


def read_smart(device: Device, *, type_hint: str | None = None) -> SmartInfo:
    """Query SMART for ``device``, trying several device types if needed."""
    if shutil.which("smartctl") is None:
        return SmartInfo(available=False, error="smartctl not found (install smartmontools)")

    last: SmartInfo | None = None
    for hint in _type_candidates(device, type_hint):
        returncode, data, stderr = _invoke(device.path, hint)
        info = parse_smart(data, returncode)
        if info.available:
            return info
        if last is None or (info.error and not last.error):
            last = info
        if not last.error and stderr.strip():
            last.error = stderr.strip()

    return last or SmartInfo(available=False, error="no smartctl output")
