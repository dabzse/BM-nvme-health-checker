"""
Interactive terminal dashboard built on ``rich``.

Runs a full-screen, auto-refreshing view of every device with keyboard
navigation.  No extra installation is needed because ``rich`` is already a
runtime dependency of the CLI's pretty output; ``pip install rich`` otherwise.
"""

from __future__ import annotations

import os
import select
import sys
import termios
import tty
from collections.abc import Callable

from rich.align import Align
from rich.console import Console
from rich.layout import Layout
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from .discovery import discover_devices
from .health import assess
from .models import Device, HealthReport, SmartInfo, Status
from .render import format_size, format_temp, health_text
from .smart import read_smart

_STATUS_STYLE = {
    Status.OK: "bold green",
    Status.WARNING: "bold yellow",
    Status.CRITICAL: "bold red",
    Status.UNKNOWN: "dim",
}
_SEVERITY_STYLE = {"info": "dim", "warning": "yellow", "critical": "red"}
_SEVERITY_MARK = {"info": "\u00b7", "warning": "!", "critical": "\u2716"}
_ESCAPES = {
    b"\x1b[A": "up",
    b"\x1b[B": "down",
    b"\x1b[C": "right",
    b"\x1b[D": "left",
}


def _tri_state(value: bool | None) -> str:
    if value is True:
        return "PASSED"
    if value is False:
        return "FAILED"
    return "-"


class Dashboard:
    """Stateful controller for the live view."""

    def __init__(
        self,
        *,
        console: Console,
        include_loops: bool = False,
        use_smart: bool = True,
        interval: float = 5.0,
        device_type: str | None = None,
        selector: Callable[[list[Device]], list[Device]] | None = None,
    ) -> None:
        self.console = console
        self.include_loops = include_loops
        self.use_smart = use_smart
        self.interval = max(1.0, float(interval))
        self.device_type = device_type
        self.selector = selector
        self.reports: list[HealthReport] = []
        self.index = 0

    # data
    def collect(self) -> None:
        devices = discover_devices(include_loops=self.include_loops)
        if self.selector is not None:
            devices = self.selector(devices)

        reports: list[HealthReport] = []
        for device in devices:
            if self.use_smart:
                smart = read_smart(device, type_hint=self.device_type)
            else:
                smart = SmartInfo(available=False, error="SMART query skipped")
            reports.append(assess(device, smart))
        reports.sort(key=lambda report: (-report.status.rank, report.device.path))
        self.reports = reports
        if self.index >= len(reports):
            self.index = max(0, len(reports) - 1)

    # rendering
    def _header(self) -> Panel:
        total = len(self.reports)
        summary = Text()
        summary.append(f"{total} device{'s' if total != 1 else ''}   ")
        for status in (Status.OK, Status.WARNING, Status.CRITICAL, Status.UNKNOWN):
            count = sum(1 for report in self.reports if report.status is status)
            if count:
                summary.append(f"{count} {status.value}  ", style=_STATUS_STYLE[status])
        summary.append("SMART: ", style="dim")
        summary.append("on" if self.use_smart else "off", style="green" if self.use_smart else "dim")
        summary.append(f"   refresh: {self.interval:g}s", style="dim")
        return Panel(
            Align.center(summary),
            title=Text(" NVMe / SSD / HDD / USB Health Monitor ", style="bold white on blue"),
            border_style="blue",
            height=3,
        )

    def _device_panel(self) -> Panel:
        table = Table(expand=True, box=None, pad_edge=False, header_style="bold cyan")
        for column in ("DEVICE", "TYPE", "MODEL", "SIZE", "TEMP", "HEALTH", "STATUS"):
            table.add_column(column)
        for position, report in enumerate(self.reports):
            device = report.device
            selected = position == self.index
            table.add_row(
                ("\u25b6 " if selected else "  ") + device.path,
                device.kind.value,
                device.model or "-",
                format_size(device.size_bytes),
                format_temp(report.smart.temperature_c),
                health_text(report),
                Text(report.status.value, style=_STATUS_STYLE[report.status]),
                style="reverse" if selected else None,
            )
        if not self.reports:
            table.add_row("no devices", "", "", "", "", "", "")
        return Panel(table, title="Devices", border_style="cyan")

    def _detail_panel(self) -> Panel:
        if not self.reports:
            body: Text = Text("No devices found.", style="dim")
        else:
            body = self._detail_body(self.reports[self.index])
        return Panel(body, title="Details", border_style="cyan")

    @staticmethod
    def _append_smart_details(smart: SmartInfo, kv) -> None:
        kv("Protocol", smart.protocol or "-")
        kv("Temperature", format_temp(smart.temperature_c))
        kv("Power-on", f"{smart.power_on_hours} h" if smart.power_on_hours is not None else "-")
        kv("SMART health", _tri_state(smart.smart_passed))
        if smart.percentage_used is not None:
            kv("Endurance used", f"{smart.percentage_used} %")
        if smart.available_spare is not None:
            spare = f"{smart.available_spare} %"
            if smart.spare_threshold is not None:
                spare += f" (threshold {smart.spare_threshold} %)"
            kv("Spare", spare)
        if smart.media_errors is not None:
            kv("Media errors", smart.media_errors)
        for label, value in (
            ("Reallocated", smart.reallocated_sectors),
            ("Pending sect.", smart.current_pending_sectors),
            ("Uncorrectable", smart.offline_uncorrectable),
            ("CRC errors", smart.udma_crc_errors),
        ):
            if value:
                kv(label, value)

    @staticmethod
    def _append_findings(text: Text, findings) -> None:
        if not findings:
            return
        text.append("\nFindings:\n", style="bold")
        for finding in findings:
            mark = _SEVERITY_MARK.get(finding.severity.value, "-")
            style = _SEVERITY_STYLE.get(finding.severity.value, "")
            text.append(f"  {mark} {finding.message}\n", style=style)

    def _detail_body(self, report: HealthReport) -> Text:
        device = report.device
        smart = report.smart
        text = Text()

        def kv(label: str, value, style: str = "") -> None:
            text.append(f"{label:<15}", style="dim")
            text.append(f"{value}\n", style=style)

        kv("Model", device.model or "-")
        kv("Serial", device.serial or "-")
        kv("Size", format_size(device.size_bytes))
        kv("Transport", device.transport or "-")
        kv("Mountpoints", ", ".join(device.mountpoints) or "-")

        if smart.available:
            self._append_smart_details(smart, kv)
        else:
            kv("SMART", smart.error or "unavailable", style="yellow")

        text.append("\n")
        text.append("Health: ", style="dim")
        text.append(health_text(report), style=_STATUS_STYLE[report.status])
        text.append(f"  ({report.status.value})\n", style=_STATUS_STYLE[report.status])

        self._append_findings(text, report.findings)
        return text

    def render(self) -> Layout:
        layout = Layout()
        layout.split_column(
            Layout(self._header(), name="header", size=3),
            Layout(name="body"),
            Layout(
                Align.center(
                    Text(
                        " \u2191/\u2193 select   r refresh   s toggle SMART   "
                        "a show all   q quit ",
                        style="dim",
                    )
                ),
                name="footer",
                size=1,
            ),
        )
        layout["body"].split_column(
            Layout(self._device_panel(), name="list", ratio=1, minimum_size=5),
            Layout(self._detail_panel(), name="detail", ratio=2),
        )
        return layout

    # input
    def _wait_key(self, fd: int) -> str | None:
        ready, _, _ = select.select([fd], [], [], self.interval)
        if not ready:
            return None
        data = os.read(fd, 32)
        if not data:
            return "q"
        if data in _ESCAPES:
            return _ESCAPES[data]
        return data.decode("utf-8", "ignore")

    def _handle(self, key: str) -> bool:
        """Apply a keypress. Returns False to quit."""
        if key in ("q", "Q", "\x03", "\x04"):
            return False
        if key in ("up", "k"):
            self.index = max(0, self.index - 1)
        elif key in ("down", "j"):
            self.index = min(len(self.reports) - 1, self.index + 1)
        elif key in ("r", "R"):
            self.collect()
        elif key in ("s", "S"):
            self.use_smart = not self.use_smart
            self.collect()
        elif key in ("a", "A"):
            self.include_loops = not self.include_loops
            self.index = 0
            self.collect()
        return True

    def run(self) -> int:
        self.collect()
        fd = sys.stdin.fileno()
        old_settings = termios.tcgetattr(fd)
        try:
            tty.setcbreak(fd)
            self.console.show_cursor(False)
            with Live(self.render(), console=self.console, screen=True, auto_refresh=False) as live:
                while True:
                    live.update(self.render(), refresh=True)
                    key = self._wait_key(fd)
                    if key is None:
                        self.collect()
                        continue
                    if not self._handle(key):
                        break
        except KeyboardInterrupt:
            pass
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)
            self.console.show_cursor(True)
        return 0


def run_dashboard(
    *,
    include_loops: bool = False,
    use_smart: bool = True,
    interval: float = 5.0,
    device_type: str | None = None,
    selector: Callable[[list[Device]], list[Device]] | None = None,
    console: Console | None = None,
) -> int:
    console = console or Console()
    dashboard = Dashboard(
        console=console,
        include_loops=include_loops,
        use_smart=use_smart,
        interval=interval,
        device_type=device_type,
        selector=selector,
    )
    if not (sys.stdin.isatty() and console.is_terminal):
        console.print(
            "[yellow]Not a terminal[/yellow] - the interactive dashboard needs a TTY. "
            "Use [bold]nvh scan[/bold] for non-interactive output."
        )
        return 0
    return dashboard.run()
