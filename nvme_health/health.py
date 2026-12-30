"""Health scoring (HDSentinel-style 0-100%) and status classification."""

from __future__ import annotations

from .models import Device, Finding, HealthReport, Severity, SmartInfo, Status

# Score thresholds: below WARNING_AT -> WARNING, below CRITICAL_AT -> CRITICAL.
WARNING_AT = 70
CRITICAL_AT = 40

_NVME_CRITICAL_BITS = {
    0x01: "available spare below threshold",
    0x02: "temperature out of range",
    0x04: "reliability degraded",
    0x08: "read-only mode",
    0x10: "volatile memory backup failed",
}


def _nvme_critical_text(value: int) -> str:
    labels = [text for bit, text in _NVME_CRITICAL_BITS.items() if value & bit]
    return ", ".join(labels) if labels else f"0x{value:02x}"


def _apply_nvme_penalties(smart: SmartInfo, penalise) -> None:
    if smart.critical_warning:
        penalise(
            70,
            Severity.CRITICAL,
            f"NVMe critical warning: {_nvme_critical_text(smart.critical_warning)}",
        )
    if smart.percentage_used is not None:
        used = max(0, min(255, smart.percentage_used))
        if used >= 100:
            penalise(70, Severity.CRITICAL, f"NVMe rated endurance consumed ({used}% used)")
        elif used >= 80:
            penalise(35, Severity.WARNING, f"NVMe endurance nearly consumed ({used}% used)")
        elif used >= 50:
            penalise(8, Severity.INFO, f"NVMe endurance {used}% used")
    if smart.media_errors:
        penalise(
            min(50, 10 + smart.media_errors),
            Severity.CRITICAL if smart.media_errors > 10 else Severity.WARNING,
            f"{smart.media_errors} NVMe media errors",
        )
    if (
        smart.available_spare is not None
        and smart.spare_threshold is not None
        and smart.available_spare <= smart.spare_threshold
    ):
        penalise(
            40,
            Severity.CRITICAL,
            f"NVMe available spare {smart.available_spare}% at/below "
            f"threshold {smart.spare_threshold}%",
        )


def _apply_ata_penalties(smart: SmartInfo, penalise) -> None:
    if smart.reallocated_sectors:
        penalise(
            min(40, 5 + smart.reallocated_sectors // 2),
            Severity.WARNING if smart.reallocated_sectors < 50 else Severity.CRITICAL,
            f"{smart.reallocated_sectors} reallocated sectors",
        )
    if smart.current_pending_sectors:
        penalise(
            min(60, 30 + smart.current_pending_sectors * 2),
            Severity.CRITICAL,
            f"{smart.current_pending_sectors} current pending sectors",
        )
    if smart.offline_uncorrectable:
        penalise(
            min(60, 20 + smart.offline_uncorrectable),
            Severity.CRITICAL,
            f"{smart.offline_uncorrectable} offline uncorrectable sectors",
        )
    if smart.reported_uncorrect:
        penalise(
            min(30, 5 + smart.reported_uncorrect),
            Severity.WARNING,
            f"{smart.reported_uncorrect} reported uncorrectable errors",
        )
    if smart.udma_crc_errors:
        penalise(
            min(15, 5 + smart.udma_crc_errors // 10),
            Severity.WARNING,
            f"{smart.udma_crc_errors} UDMA CRC errors (check cable/port)",
        )
    if smart.ssd_life_left is not None and smart.ssd_life_left <= 20:
        penalise(30, Severity.WARNING, f"SSD life remaining {smart.ssd_life_left}%")


def _apply_temperature_penalties(smart: SmartInfo, penalise) -> None:
    if smart.temperature_c is None:
        return
    if smart.temperature_c >= 70:
        penalise(25, Severity.CRITICAL, f"Temperature {smart.temperature_c}\u00b0C is critically high")
    elif smart.temperature_c >= 60:
        penalise(10, Severity.WARNING, f"Temperature {smart.temperature_c}\u00b0C is high")


def _status_for_score(score: int) -> Status:
    if score < CRITICAL_AT:
        return Status.CRITICAL
    if score < WARNING_AT:
        return Status.WARNING
    return Status.OK


def assess(device: Device, smart: SmartInfo) -> HealthReport:
    """Score a device from 100 (perfect) downwards based on SMART signals."""
    findings: list[Finding] = []
    score = 100

    def penalise(points: int, severity: Severity, message: str) -> None:
        nonlocal score
        score -= points
        findings.append(Finding(severity, message))

    if not smart.available:
        findings.append(Finding(Severity.WARNING, smart.error or "SMART data unavailable"))
        return HealthReport(
            device=device, smart=smart, score=None, status=Status.UNKNOWN, findings=findings
        )

    if smart.smart_passed is False:
        penalise(90, Severity.CRITICAL, "SMART overall-health self-assessment FAILED")

    _apply_nvme_penalties(smart, penalise)
    _apply_ata_penalties(smart, penalise)
    _apply_temperature_penalties(smart, penalise)

    score = max(0, min(100, score))
    return HealthReport(
        device=device, smart=smart, score=score, status=_status_for_score(score), findings=findings
    )


def overall_exit_code(reports: list[HealthReport]) -> int:
    """0 = all fine, 1 = at least one warning, 2 = at least one critical."""
    if any(report.status is Status.CRITICAL for report in reports):
        return 2
    if any(report.status is Status.WARNING for report in reports):
        return 1
    return 0
