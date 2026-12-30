"""Command line interface: ``nvh`` / ``nvme-health`` / ``python -m nvme_health``."""

from __future__ import annotations

import argparse
import sys

from . import __version__
from .discovery import discover_devices
from .health import assess, overall_exit_code
from .models import DeviceKind, SmartInfo
from .render import (
    Colorizer,
    render_detail,
    render_devices_table,
    render_reports_table,
    reports_to_json,
)
from .smart import read_smart

_KINDS = {
    "nvme": DeviceKind.NVME,
    "ssd": DeviceKind.SSD,
    "hdd": DeviceKind.HDD,
    "usb": DeviceKind.USB,
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="nvh",
        description="HDSentinel-style health checker for NVMe, SSD, HDD and USB drives.",
        epilog="Run as root (sudo) to read SMART data; device discovery works without it.",
    )
    parser.add_argument(
        "command",
        nargs="?",
        default="scan",
        choices=["scan", "list", "info", "tui", "gui"],
        help="scan all devices (default), list them, show 'info', or run the live 'tui' / 'gui'",
    )
    parser.add_argument("devices", nargs="*", help="device paths to inspect (for 'info')")
    parser.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    parser.add_argument("--no-smart", action="store_true", help="skip SMART queries (discovery only)")
    parser.add_argument("--all", action="store_true", help="include loop and other pseudo devices")
    parser.add_argument(
        "-d", "--device", action="append", default=[], metavar="PATH",
        help="restrict the scan to a device path (repeatable)",
    )
    parser.add_argument(
        "-t", "--kind", action="append", default=[], choices=sorted(_KINDS),
        help="restrict the scan to a device kind (repeatable)",
    )
    parser.add_argument(
        "--device-type", metavar="TYPE", help="force 'smartctl -d TYPE' for every device"
    )
    parser.add_argument(
        "--interval", type=float, default=5.0, metavar="SECONDS",
        help="TUI/GUI auto-refresh interval (default: 5)",
    )
    parser.add_argument("--no-color", action="store_true", help="disable coloured output")
    parser.add_argument("-v", "--verbose", action="store_true", help="also print per-device detail")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def _select(devices, args):
    selected = list(devices)
    if args.kind:
        wanted = {_KINDS[kind] for kind in args.kind}
        selected = [device for device in selected if device.kind in wanted]

    requested = list(args.device)
    if args.command == "info":
        requested += args.devices
    if requested:
        wanted = {path.strip() for path in requested}
        selected = [
            device
            for device in selected
            if {device.path, device.name, f"/dev/{device.name}"} & wanted
        ]
    return selected


def _collect_cli_reports(devices, args):
    reports = []
    for device in devices:
        if args.no_smart:
            smart = SmartInfo(available=False, error="SMART query skipped (--no-smart)")
        else:
            smart = read_smart(device, type_hint=args.device_type)
        reports.append(assess(device, smart))
    reports.sort(key=lambda report: (-report.status.rank, report.device.path))
    return reports


def _print_reports(reports, args, color: Colorizer) -> None:
    if args.command == "info":
        for index, report in enumerate(reports):
            if index:
                print()
            print(render_detail(report, color))
        return

    print(render_reports_table(reports, color))
    print()
    print(color.summary(reports))
    if args.verbose:
        for report in reports:
            print()
            print(render_detail(report, color))


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    color = Colorizer(enabled=not args.no_color and sys.stdout.isatty())

    if args.command == "tui":
        from .tui import run_dashboard

        return run_dashboard(
            include_loops=args.all,
            use_smart=not args.no_smart,
            interval=args.interval,
            device_type=args.device_type,
            selector=lambda devices: _select(devices, args),
        )

    if args.command == "gui":
        from .gui import run_gui

        return run_gui(
            include_loops=args.all,
            use_smart=not args.no_smart,
            interval=args.interval,
            device_type=args.device_type,
            selector=lambda devices: _select(devices, args),
        )

    devices = _select(discover_devices(include_loops=args.all), args)

    if not devices:
        print("No matching block devices found.", file=sys.stderr)
        return 0

    if args.command == "list":
        print(render_devices_table(devices, color))
        return 0

    reports = _collect_cli_reports(devices, args)

    if args.json:
        print(reports_to_json(reports))
    else:
        _print_reports(reports, args, color)
    return overall_exit_code(reports)
