"""Tests for the health scoring logic."""

import unittest

from nvme_health.health import assess, overall_exit_code
from nvme_health.models import Device, DeviceKind, Severity, SmartInfo, Status


def make_device(kind=DeviceKind.NVME) -> Device:
    return Device(name="nvme0n1", path="/dev/nvme0n1", kind=kind)


class AssessTests(unittest.TestCase):
    def test_healthy_nvme_scores_100(self):
        smart = SmartInfo(
            available=True,
            protocol="NVMe",
            smart_passed=True,
            temperature_c=33,
            percentage_used=2,
            available_spare=100,
            spare_threshold=10,
            media_errors=0,
        )
        report = assess(make_device(), smart)
        self.assertEqual(report.score, 100)
        self.assertIs(report.status, Status.OK)

    def test_unavailable_smart_is_unknown(self):
        report = assess(make_device(), SmartInfo(available=False, error="Permission denied"))
        self.assertIsNone(report.score)
        self.assertIs(report.status, Status.UNKNOWN)

    def test_failed_smart_assessment_is_critical(self):
        smart = SmartInfo(available=True, protocol="ATA", smart_passed=False)
        report = assess(make_device(DeviceKind.HDD), smart)
        self.assertLessEqual(report.score, 15)
        self.assertIs(report.status, Status.CRITICAL)
        self.assertTrue(
            any(finding.severity is Severity.CRITICAL for finding in report.findings)
        )

    def test_pending_sectors_drop_score(self):
        healthy = SmartInfo(available=True, protocol="ATA", smart_passed=True)
        failing = SmartInfo(
            available=True, protocol="ATA", smart_passed=True, current_pending_sectors=5
        )
        self.assertEqual(assess(make_device(), healthy).score, 100)
        report = assess(make_device(), failing)
        self.assertLess(report.score, 100)
        self.assertIs(report.status, Status.WARNING)

    def test_high_endurance_use_warns(self):
        smart = SmartInfo(
            available=True, protocol="NVMe", smart_passed=True, percentage_used=90
        )
        report = assess(make_device(), smart)
        self.assertIs(report.status, Status.WARNING)

    def test_nvme_critical_warning_is_critical(self):
        smart = SmartInfo(
            available=True, protocol="NVMe", smart_passed=True, critical_warning=0x04
        )
        report = assess(make_device(), smart)
        self.assertIs(report.status, Status.CRITICAL)


class ExitCodeTests(unittest.TestCase):
    def test_exit_codes(self):
        ok = assess(make_device(), SmartInfo(available=True, smart_passed=True))
        warn = assess(make_device(), SmartInfo(available=True, smart_passed=True, percentage_used=90))
        crit = assess(make_device(), SmartInfo(available=True, smart_passed=False))
        self.assertEqual(overall_exit_code([ok]), 0)
        self.assertEqual(overall_exit_code([ok, warn]), 1)
        self.assertEqual(overall_exit_code([ok, crit]), 2)


if __name__ == "__main__":
    unittest.main()
