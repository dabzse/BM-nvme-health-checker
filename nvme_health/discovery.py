"""
Enumerate block devices and classify them (NVMe / SSD / HDD / USB).

Discovery is intentionally dependency-free and unprivileged: it relies on the
standard ``lsblk`` utility (JSON output) and a couple of ``/sys/block``
attributes.  It therefore always works, even when SMART reads do not.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess

from .models import Device, DeviceKind

_SYS_BLOCK = "/sys/block"

# Preferred lsblk columns, most informative first.  Older lsblk builds may not
# know a column, so we fall back to a reduced set.
_COLUMN_SETS = [
    ["NAME", "TYPE", "SIZE", "MODEL", "SERIAL", "TRAN", "ROTA", "VENDOR", "RM", "MOUNTPOINT"],
    ["NAME", "TYPE", "SIZE", "MODEL", "TRAN", "ROTA"],
]


def _read_sys_file(path: str) -> str | None:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return handle.read().strip()
    except OSError:
        return None


def _run_lsblk(include_loops: bool = False) -> list[dict]:
    if shutil.which("lsblk") is None:
        return []
    base = ["lsblk"] + (["-a"] if include_loops else [])
    for columns in _COLUMN_SETS:
        command = base + ["-J", "-b", "-o", ",".join(columns)]
        try:
            proc = subprocess.run(command, capture_output=True, text=True, check=False)
        except OSError:
            return []
        if proc.returncode != 0 or not proc.stdout.strip():
            continue
        try:
            return json.loads(proc.stdout).get("blockdevices") or []
        except json.JSONDecodeError:
            continue
    return []


def _collect_mountpoints(node: dict) -> list[str]:
    found: list[str] = []

    def visit(item: dict) -> None:
        value = item.get("mountpoint")
        if isinstance(value, str) and value:
            found.append(value)
        for child in item.get("children") or []:
            if isinstance(child, dict):
                visit(child)

    visit(node)
    return found


def _as_bool(value) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return bool(value)
    if isinstance(value, str):
        if value in ("1", "true", "True"):
            return True
        if value in ("0", "false", "False"):
            return False
    return None


def _clean(value) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value or None


def _classify(name: str, transport: str | None, rotational: bool | None) -> DeviceKind:
    transport = (transport or "").lower()
    if transport == "usb":
        return DeviceKind.USB
    if name.startswith("nvme") or transport == "nvme":
        return DeviceKind.NVME
    if rotational is True:
        return DeviceKind.HDD
    if rotational is False:
        return DeviceKind.SSD
    return DeviceKind.UNKNOWN


def discover_devices(include_loops: bool = False) -> list[Device]:
    """Return every physical block device found via ``lsblk``."""
    devices: list[Device] = []
    for node in _run_lsblk(include_loops):
        node_type = node.get("type")
        if node_type != "disk" and not (include_loops and node_type == "loop"):
            continue
        name = _clean(node.get("name"))
        if not name:
            continue

        rotational = _as_bool(node.get("rota"))
        if rotational is None:
            rotational = _as_bool(_read_sys_file(os.path.join(_SYS_BLOCK, name, "rotational")))

        removable = _as_bool(node.get("rm"))
        if removable is None:
            removable = _as_bool(_read_sys_file(os.path.join(_SYS_BLOCK, name, "removable")))

        transport = _clean(node.get("tran"))
        size = node.get("size")
        if not isinstance(size, int):
            size = None

        devices.append(
            Device(
                name=name,
                path=f"/dev/{name}",
                kind=_classify(name, transport, rotational),
                size_bytes=size,
                model=_clean(node.get("model")),
                serial=_clean(node.get("serial")),
                transport=transport,
                rotational=rotational,
                mountpoints=_collect_mountpoints(node),
                removable=removable,
            )
        )

    devices.sort(key=lambda device: device.path)
    return devices
