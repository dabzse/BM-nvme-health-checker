"""Tests for smartctl JSON parsing."""

import unittest

from nvme_health.smart import parse_smart

NVME_SAMPLE = {
    "device": {"name": "/dev/nvme0n1", "type": "nvme", "protocol": "NVMe"},
    "smart_status": {"passed": True},
    "temperature": {"current": 33},
    "nvme_smart_health_information_log": {
        "critical_warning": 0,
        "temperature": 33,
        "available_spare": 100,
        "available_spare_threshold": 10,
        "percentage_used": 2,
        "power_on_hours": 1234,
        "power_cycles": 10,
        "unsafe_shutdowns": 1,
        "media_errors": 0,
    },
}

ATA_SAMPLE = {
    "device": {"name": "/dev/sda", "type": "ata", "protocol": "ATA"},
    "smart_status": {"passed": False},
    "temperature": {"current": 41},
    "power_on_time": {"hours": 20000},
    "ata_smart_attributes": {
        "table": [
            {"id": 5, "name": "Reallocated_Sector_Ct", "value": 100, "raw": {"value": 8, "string": "8"}},
            {"id": 197, "name": "Current_Pending_Sector", "value": 100, "raw": {"value": 3, "string": "3"}},
            {"id": 198, "name": "Offline_Uncorrectable", "value": 100, "raw": {"value": 0, "string": "0"}},
            {"id": 199, "name": "UDMA_CRC_Error_Count", "value": 200, "raw": {"value": 0, "string": "0"}},
            {"id": 233, "name": "Media_Wearout_Indicator", "value": 92, "raw": {"value": 0, "string": "0"}},
        ]
    },
}

PERMISSION_DENIED = {
    "smartctl": {
        "exit_status": 2,
        "messages": [
            {
                "string": "Smartctl open device: /dev/nvme0n1 failed: Permission denied",
                "severity": "error",
            }
        ],
    },
}


class ParseSmartTests(unittest.TestCase):
    def test_parses_nvme_health_log(self):
        info = parse_smart(NVME_SAMPLE)
        self.assertTrue(info.available)
        self.assertEqual(info.protocol, "NVMe")
        self.assertTrue(info.smart_passed)
        self.assertEqual(info.temperature_c, 33)
        self.assertEqual(info.percentage_used, 2)
        self.assertEqual(info.available_spare, 100)
        self.assertEqual(info.spare_threshold, 10)
        self.assertEqual(info.media_errors, 0)
        self.assertEqual(info.power_on_hours, 1234)

    def test_parses_ata_attributes(self):
        info = parse_smart(ATA_SAMPLE)
        self.assertTrue(info.available)
        self.assertEqual(info.protocol, "ATA")
        self.assertFalse(info.smart_passed)
        self.assertEqual(info.temperature_c, 41)
        self.assertEqual(info.power_on_hours, 20000)
        self.assertEqual(info.reallocated_sectors, 8)
        self.assertEqual(info.current_pending_sectors, 3)
        self.assertEqual(info.offline_uncorrectable, 0)
        self.assertEqual(info.udma_crc_errors, 0)
        self.assertEqual(info.ssd_life_left, 92)

    def test_permission_denied_is_unavailable_with_message(self):
        info = parse_smart(PERMISSION_DENIED, exit_status=2)
        self.assertFalse(info.available)
        self.assertEqual(info.exit_status, 2)
        self.assertIn("Permission denied", info.error)

    def test_none_input(self):
        info = parse_smart(None)
        self.assertFalse(info.available)
        self.assertIsNone(info.protocol)


if __name__ == "__main__":
    unittest.main()
