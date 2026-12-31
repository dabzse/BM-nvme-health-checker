"""
Tkinter desktop GUI: an HDSentinel-style window for every drive.

Uses only the standard library (``tkinter``), so it runs anywhere Python is
installed with Tk.  Scanning happens on a background thread so the window
stays responsive, and the results are handed back to the Tk event loop via
``root.after``.
"""

from __future__ import annotations

import logging
import queue
import sys
import threading
import time
import webbrowser
from collections.abc import Callable

from . import __version__
from .models import Device, HealthReport, Status
from .render import format_size, format_temp, health_text
from .scan import collect_reports

APP_NAME = "NVMe / SSD / HDD / USB Health Checker"
APP_VERSION = __version__
APP_DEVELOPER = "Mihaly Nyilas"
APP_EMAIL = "dr.dabzse@gmail.com"
APP_REPO = "https://github.com/dabzse/BM-nvme-health-checker"

# Width of the left device-list panel in pixels.
LEFT_PANEL_WIDTH = 713

_STATUS_COLOR = {
    Status.OK: "#2e8b57",
    Status.WARNING: "#c8860d",
    Status.CRITICAL: "#c0392b",
    Status.UNKNOWN: "#7f8c8d",
}
_SEVERITY_COLOR = {"info": "#7f8c8d", "warning": "#c8860d", "critical": "#c0392b"}
_SEVERITY_MARK = {"info": "\u00b7", "warning": "!", "critical": "\u2716"}

# ATA SMART attributes that matter most for drive health (shown by ID).
_CRITICAL_ATTRS = (
    (0x05, "Reallocated_Sector_Ct"),
    (0x0A, "Spin_Retry_Count"),
    (0xB7, "Runtime_Bad_Block"),
    (0xB8, "End-to-End_Error"),
    (0xBB, "Reported_Uncorrect"),
    (0xC4, "Reallocated_Event_Count"),
    (0xC5, "Current_Pending_Sector"),
    (0xC6, "Offline_Uncorrectable"),
    (0xC7, "UDMA_CRC_Error_Count"),
    (0xC8, "Multi_Zone_Error_Rate"),
    (0xE7, "SSD_Life_Left"),
    (0xE9, "Media_Wearout_Indicator"),
)
# Of those, the ones that should never be non-zero on a healthy drive.
_FAULT_ATTRS = {0x05, 0x0A, 0xB7, 0xB8, 0xBB, 0xC4, 0xC5, 0xC6, 0xC7, 0xC8}
# Of those, the ones whose normalised value (life remaining, %) is the number
# worth showing rather than the raw counter.
_VALUE_ATTRS = {0xE7, 0xE9}

# Maximum character width of the device-info table so it fits the info pane.
_MAX_TABLE_WIDTH = 34

# A 64x64 PNG (green rounded square with a white tick) used as the window and
# taskbar icon.  Embedded as base64 so the app stays a single, dependency-free
# package with no external asset files to install.
_ICON_PNG_BASE64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAEAAAABACAYAAACqaXHeAAAB80lEQVR42u2bsU7EMAyG+yB9"
    "BvY+AI9wYuEJ2Cox8gYnlZX5JJaOiIWJrQxMbIi1QrqBiRcIMbosEW3c4LpJbEuWTnenU/zJ"
    "+ev44qpC2Nn+orHeWe+tm4S9P62zqSjM/lBrfUw86CmHdbexgdfWh0wD9x3iqJcEvyskcN93"
    "koMPQzilvRHg9RSAQQiAYUrtjSBvfQCjMACjX+QYgd44AJ1QAJ0D0AsF0DsARqorAAWgABRA"
    "lgDO767M9cPtr8NrUQAgaN/gPREA/greWUwmZAUAAjx+f00CiMmCrADMBV88gKf3FxOyYrfA"
    "/vkQDB6+U6QIXt7fBIOH7CjyMRgSPTD4vNhC6O3zY5V9nwUAjOjFFj/JA5grdpwdXh/LPAus"
    "LXqrAKA6mGBF77/7nhQA5cGEQ/RIAcBiqAQK9jSH6JECCIkVdsGcoscKAAxELTaLnMHWSLIj"
    "hFn8nGhtIXosIogNAlPshDIoiccgJhAfwlait1ohhIHg9jImayiLHbZKEANhCags2+KYYmZL"
    "0VsdAEbZtxQ9lsNQLITYtlaSp8GlELhEj/U4jDnaUrS1ku4HhB553KK3SUNkDgJHsZNER4iy"
    "b5Dt3+NUnSO9H6AA6AGIvyco/qao7LvC4m+L67yATozozJBOjencoE6O6uywTo9LtR/9BlgD"
    "/Sb9/AAAAABJRU5ErkJggg=="
)


def _apply_window_icon(root, tk):
    """Set the window / taskbar icon from the embedded PNG, best-effort.

    Returns the ``PhotoImage`` (the caller must keep a reference so Tk does not
    garbage-collect it) or ``None`` if the platform cannot load it.
    """
    try:
        image = tk.PhotoImage(data=_ICON_PNG_BASE64)
        root.iconphoto(True, image)
        return image
    except Exception:  # noqa: BLE001
        # The icon is cosmetic, never fatal.
        return None


def _tri_state(value: bool | None) -> str:
    if value is True:
        return "PASSED"
    if value is False:
        return "FAILED"
    return "-"


def _as_int(value) -> int | None:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    try:
        return int(str(value).split()[0])
    except (TypeError, ValueError, IndexError):
        return None


def _ata_label(transport: str | None) -> str:
    """Bus label for ATA-attributed drives (SATA / ATA / USB / ...)."""
    transport = (transport or "").lower()
    if transport == "sata":
        return "SATA"
    if transport in ("ata", "pata", ""):
        return "ATA"
    return transport.upper()


def _ata_attr_value(attr_id: int, attribute: dict) -> int:
    if attr_id in _VALUE_ATTRS:
        # Wear/life attributes: the normalised value is the life
        # remaining percentage, which is the number that matters.
        value = _as_int(attribute.get("value"))
    else:
        raw = attribute.get("raw")
        if isinstance(raw, dict):
            raw = raw.get("value")
        value = _as_int(raw)
    return 0 if value is None else value


def _ata_critical_diagnostics(
    table: list, transport: str | None = None
) -> list[tuple[str, str, str, bool]]:
    label = _ata_label(transport)
    by_id = {}
    for attribute in table:
        attr_id = _as_int(attribute.get("id"))
        if attr_id is not None:
            by_id[attr_id] = attribute

    rows: list[tuple[str, str, str, bool]] = []
    for attr_id, default_name in _CRITICAL_ATTRS:
        attribute = by_id.get(attr_id)
        if attribute is None:
            continue
        value = _ata_attr_value(attr_id, attribute)
        fault = attr_id in _FAULT_ATTRS and value > 0
        rows.append(
            (
                f"{label} {attr_id:02X}",
                attribute.get("name") or default_name,
                str(value),
                fault,
            )
        )
    return rows


def _nvme_critical_diagnostics(log: dict) -> list[tuple[str, str, str, bool]]:
    spare_threshold = _as_int(log.get("available_spare_threshold"))
    checks = (
        ("Critical_Warning", "critical_warning", "", lambda v: v > 0),
        ("Media_Errors", "media_errors", "", lambda v: v > 0),
        (
            "Available_Spare",
            "available_spare",
            " %",
            lambda v: spare_threshold is not None and v <= spare_threshold,
        ),
        ("Percentage_Used", "percentage_used", " %", lambda v: v >= 100),
        ("Unsafe_Shutdowns", "unsafe_shutdowns", "", lambda v: False),
        ("Power_Cycles", "power_cycles", "", lambda v: False),
        ("Controller_Busy_Time", "controller_busy_time", " min", lambda v: False),
        ("Num_Err_Log_Entries", "num_err_log_entries", "", lambda v: v > 0),
        ("Warning_Temp_Time", "warning_temp_time", " min", lambda v: False),
        ("Critical_Comp_Time", "critical_comp_time", " min", lambda v: False),
    )
    rows: list[tuple[str, str, str, bool]] = []
    index = 1
    for name, field, suffix, faulty in checks:
        value = _as_int(log.get(field))
        if value is None:
            continue
        rows.append((f"NVMe {index:02d}", name, f"{value}{suffix}", bool(faulty(value))))
        index += 1
    return rows


def _critical_diagnostics(
    smart, transport: str | None = None
) -> list[tuple[str, str, str, bool]]:
    """Key SMART diagnostics as ``(id, name, value, is_fault)`` rows.

    ATA drives expose numbered attributes (05, C5, ...); NVMe drives expose a
    health log instead, so both are normalised into the same shape.  ``id`` is
    prefixed with the bus (``SATA`` / ``ATA`` / ``NVMe`` / ...) so the two
    numbering schemes are never confused.
    """
    data = smart.raw or {}

    table = (data.get("ata_smart_attributes") or {}).get("table")
    if isinstance(table, list):
        return _ata_critical_diagnostics(table, transport)

    # NVMe has no ATA-style attribute IDs, so number the must-see health-log
    # entries sequentially.
    log = data.get("nvme_smart_health_information_log")
    if isinstance(log, dict):
        return _nvme_critical_diagnostics(log)
    return []


class GuiApp:
    """The main application window and its controller logic."""

    def __init__(
        self,
        root,
        *,
        use_smart: bool = True,
        include_loops: bool = False,
        interval: float = 5.0,
        device_type: str | None = None,
        selector: Callable[[list[Device]], list[Device]] | None = None,
    ) -> None:
        import tkinter as tk
        from tkinter import ttk

        self._tk = tk
        self._ttk = ttk
        self.root = root
        self.use_smart = use_smart
        self.include_loops = include_loops
        self.interval = max(1.0, float(interval))
        self.device_type = device_type
        self.selector = selector

        self.reports: list[HealthReport] = []
        self.selected_path: str | None = None
        self._queue: queue.Queue = queue.Queue()
        self._scanning = False
        self._auto_refresh = False
        self._after_id: str | None = None

        root.title("NVMe / SSD / HDD / USB Health Monitor")
        root.geometry("1082x726")
        root.minsize(1082, 726)
        # Keep a reference: Tk does not own the image, so it would be collected.
        self._icon = _apply_window_icon(root, self._tk)

        self._build_toolbar()
        self._build_body()
        self._build_status_bar()

        # Give the left device-list panel its fixed default width once the
        # window has been laid out.
        root.after(0, self._apply_left_panel_width)

        root.protocol("WM_DELETE_WINDOW", self._on_close)
        root.bind("<F5>", lambda _event: self.refresh())
        root.bind("<Control-r>", lambda _event: self.refresh())
        root.bind("<Escape>", lambda _event: self._on_close())

        self.refresh()
        self._schedule_auto_refresh()

    # layout
    def _build_toolbar(self) -> None:
        tk = self._tk
        ttk = self._ttk
        bar = ttk.Frame(self.root, padding=(8, 6))
        bar.pack(side=tk.TOP, fill=tk.X)

        self.title_label = ttk.Label(
            bar,
            text="Disk Health Monitor",
            font=("TkDefaultFont", 13, "bold"),
        )
        self.title_label.pack(side=tk.LEFT)

        ttk.Button(bar, text="Refresh", command=self.refresh).pack(side=tk.LEFT, padx=(12, 4))

        self.smart_var = tk.BooleanVar(value=self.use_smart)
        ttk.Checkbutton(
            bar, text="SMART", variable=self.smart_var, command=self._on_toggle_smart
        ).pack(side=tk.LEFT, padx=4)

        self.all_var = tk.BooleanVar(value=self.include_loops)
        ttk.Checkbutton(
            bar, text="All devices", variable=self.all_var, command=self._on_toggle_all
        ).pack(side=tk.LEFT, padx=4)

        self.auto_var = tk.BooleanVar(value=self._auto_refresh)
        ttk.Checkbutton(
            bar, text="Auto-refresh", variable=self.auto_var, command=self._on_toggle_auto
        ).pack(side=tk.LEFT, padx=4)

        ttk.Label(bar, text="every").pack(side=tk.LEFT, padx=(8, 2))
        self.interval_var = tk.DoubleVar(value=self.interval)
        ttk.Spinbox(
            bar,
            from_=1,
            to=3600,
            increment=1,
            width=5,
            textvariable=self.interval_var,
            command=self._on_interval_change,
        ).pack(side=tk.LEFT)
        ttk.Label(bar, text="s").pack(side=tk.LEFT, padx=(2, 0))

        self.scan_label = ttk.Label(bar, text="", foreground="#7f8c8d")
        self.scan_label.pack(side=tk.RIGHT)

    def _build_body(self) -> None:
        tk = self._tk
        ttk = self._ttk

        pane = ttk.Panedwindow(self.root, orient=tk.HORIZONTAL)
        pane.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=8, pady=(0, 4))
        self.pane = pane

        # Left: device list.
        list_frame = ttk.Frame(pane)
        columns = ("device", "kind", "model", "size", "temp", "health", "status")
        self.tree = ttk.Treeview(
            list_frame, columns=columns, show="headings", selectmode="browse"
        )
        headings = {
            "device": ("Device", 120),
            "kind": ("Type", 70),
            "model": ("Model", 220),
            "size": ("Size", 90),
            "temp": ("Temp", 70),
            "health": ("Health", 80),
            "status": ("Status", 100),
        }
        for key, (text, width) in headings.items():
            self.tree.heading(key, text=text)
            anchor = tk.W if key == "device" else tk.CENTER
            self.tree.column(key, width=width, anchor=anchor, stretch=(key == "model"))

        for status in Status:
            self.tree.tag_configure(status.name.lower(), foreground=_STATUS_COLOR[status])

        scroll = ttk.Scrollbar(list_frame, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        pane.add(list_frame, weight=0)

        # Right: info section with a header bar (title + About button).
        detail_frame = ttk.Frame(pane)

        header = ttk.Frame(detail_frame, padding=(8, 4))
        header.pack(side=tk.TOP, fill=tk.X)
        ttk.Label(
            header, text="Device info", font=("TkDefaultFont", 10, "bold")
        ).pack(side=tk.LEFT)
        ttk.Button(header, text="About", width=7, command=self._show_about).pack(
            side=tk.RIGHT
        )

        body = ttk.Frame(detail_frame)
        body.pack(side=tk.TOP, fill=tk.BOTH, expand=True)

        # Resolve the real monospace family once and derive a bold variant from
        # it, so bold rows keep the exact same column width as regular rows.
        import tkinter.font as tkfont

        self._fixed_font = tkfont.nametofont("TkFixedFont").copy()
        self._fixed_font.configure(size=10)
        self._fixed_bold = self._fixed_font.copy()
        self._fixed_bold.configure(weight="bold")

        self.detail = tk.Text(
            body,
            wrap=tk.WORD,
            width=48,
            state=tk.DISABLED,
            relief=tk.FLAT,
            padx=10,
            pady=8,
            font=self._fixed_font,
        )
        detail_scroll = ttk.Scrollbar(
            body, orient=tk.VERTICAL, command=self.detail.yview
        )
        self.detail.configure(yscrollcommand=detail_scroll.set)
        self.detail.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        detail_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self._configure_detail_tags()
        pane.add(detail_frame, weight=1)

    def _apply_left_panel_width(self) -> None:
        """Pin the left device-list panel to ``LEFT_PANEL_WIDTH`` pixels."""
        try:
            self.root.update_idletasks()
            self.pane.sashpos(0, LEFT_PANEL_WIDTH)
        except Exception:
            # Sash positioning is best-effort, never fatal.
            logging.getLogger(__name__).debug(
                "Could not set left panel width", exc_info=True
            )

    def _configure_detail_tags(self) -> None:
        self.detail.tag_configure("dim", foreground="#7f8c8d")
        self.detail.tag_configure("bold", font=self._fixed_bold)
        for status in Status:
            self.detail.tag_configure(status.name.lower(), foreground=_STATUS_COLOR[status])
        for severity, color in _SEVERITY_COLOR.items():
            self.detail.tag_configure(severity, foreground=color)

    def _build_status_bar(self) -> None:
        tk = self._tk
        ttk = self._ttk
        bar = ttk.Frame(self.root, padding=(8, 4))
        bar.pack(side=tk.BOTTOM, fill=tk.X)
        self.status_label = ttk.Label(bar, text="")
        self.status_label.pack(side=tk.LEFT)
        self.time_label = ttk.Label(bar, text="", foreground="#7f8c8d")
        self.time_label.pack(side=tk.RIGHT)

    # actions
    def _on_toggle_smart(self) -> None:
        self.use_smart = bool(self.smart_var.get())
        self.refresh()

    def _on_toggle_all(self) -> None:
        self.include_loops = bool(self.all_var.get())
        self.refresh()

    def _on_toggle_auto(self) -> None:
        self._auto_refresh = bool(self.auto_var.get())
        if self._auto_refresh:
            self._schedule_auto_refresh()
        else:
            self._cancel_auto_refresh()

    def _on_interval_change(self) -> None:
        try:
            self.interval = max(1.0, float(self.interval_var.get()))
        except (TypeError, ValueError):
            self.interval = 5.0
            self.interval_var.set(self.interval)
        if self._auto_refresh:
            self._schedule_auto_refresh()

    def refresh(self) -> None:
        """Kick off a background scan unless one is already running."""
        if self._scanning:
            return
        self._scanning = True
        self.scan_label.configure(text="scanning\u2026")
        thread = threading.Thread(target=self._scan_worker, daemon=True)
        thread.start()
        self.root.after(100, self._drain_queue)

    def _scan_worker(self) -> None:
        try:
            reports = collect_reports(
                use_smart=self.use_smart,
                include_loops=self.include_loops,
                device_type=self.device_type,
                selector=self.selector,
            )
            self._queue.put((reports, None))
        except Exception as exc:  # noqa: BLE001 - surface any failure in the UI
            self._queue.put(([], exc))

    def _drain_queue(self) -> None:
        try:
            reports, error = self._queue.get_nowait()
        except queue.Empty:
            self.root.after(100, self._drain_queue)
            return

        self._scanning = False
        self.scan_label.configure(text="")
        if error is not None:
            self.status_label.configure(text=f"Scan failed: {error}")
            return
        self._apply(reports)

    # rendering
    def _apply(self, reports: list[HealthReport]) -> None:
        previous = self.selected_path or (self.reports[0].device.path if self.reports else None)
        self.reports = reports

        self.tree.delete(*self.tree.get_children())
        for report in reports:
            device = report.device
            self.tree.insert(
                "",
                "end",
                iid=device.path,
                values=(
                    device.path,
                    device.kind.value,
                    device.model or "-",
                    format_size(device.size_bytes),
                    format_temp(report.smart.temperature_c),
                    health_text(report),
                    report.status.value,
                ),
                tags=(report.status.name.lower(),),
            )

        target = previous if any(r.device.path == previous for r in reports) else None
        if target is None and reports:
            target = reports[0].device.path
        self.selected_path = target
        if target is not None:
            self.tree.selection_set(target)
            self.tree.focus(target)
        self._update_detail()

        self._update_summary()
        self.time_label.configure(text=time.strftime("updated %H:%M:%S"))

    def _update_summary(self) -> None:
        total = len(self.reports)
        counts = dict.fromkeys(Status, 0)
        for report in self.reports:
            counts[report.status] += 1
        parts = [f"{total} device{'s' if total != 1 else ''}"]
        for status in (Status.OK, Status.WARNING, Status.CRITICAL, Status.UNKNOWN):
            if counts[status]:
                parts.append(f"{counts[status]} {status.value}")
        self.status_label.configure(text="   ".join(parts))

    def _on_select(self, _event=None) -> None:
        selection = self.tree.selection()
        if selection:
            self.selected_path = selection[0]
            self._update_detail()

    def _current_report(self) -> HealthReport | None:
        if not self.selected_path:
            return None
        for report in self.reports:
            if report.device.path == self.selected_path:
                return report
        return None

    def _update_detail(self) -> None:
        report = self._current_report()
        self.detail.configure(state=self._tk.NORMAL)
        self.detail.delete("1.0", self._tk.END)
        if report is None:
            self.detail.insert(self._tk.END, "No device selected.", "dim")
        else:
            for text, tag in self._detail_segments(report):
                self.detail.insert(self._tk.END, text, tag)
        self.detail.configure(state=self._tk.DISABLED)

    @staticmethod
    def _detail_rows(device: Device, smart) -> list[tuple[str, str, str]]:
        rows: list[tuple[str, str, str]] = [
            ("Device", device.path, ""),
            ("Model", device.model or "-", ""),
            ("Serial", device.serial or "-", ""),
            ("Size", format_size(device.size_bytes), ""),
            ("Transport", device.transport or "-", ""),
            ("Mountpoints", ", ".join(device.mountpoints) or "-", ""),
        ]
        if not smart.available:
            rows.append(("SMART", smart.error or "unavailable", "warning"))
            return rows

        rows.extend(
            [
                ("Protocol", smart.protocol or "-", ""),
                ("Temperature", format_temp(smart.temperature_c), ""),
                (
                    "Power-on",
                    f"{smart.power_on_hours} h"
                    if smart.power_on_hours is not None
                    else "-",
                    "",
                ),
            ]
        )
        if smart.percentage_used is not None:
            rows.append(("Endurance used", f"{smart.percentage_used} %", ""))
        if smart.available_spare is not None:
            spare = f"{smart.available_spare} %"
            if smart.spare_threshold is not None:
                spare += f" (min {smart.spare_threshold} %)"
            rows.append(("Spare", spare, ""))
        if smart.media_errors is not None:
            rows.append(("Media errors", str(smart.media_errors), ""))
        if smart.ssd_life_left is not None:
            rows.append(("Life left", f"{smart.ssd_life_left} %", ""))
        return rows

    @staticmethod
    def _table_segments(rows: list[tuple[str, str, str]]) -> list[tuple[str, str]]:
        label_width = max(len(label) for label, _value, _tag in rows)
        # Keep the table within the narrow info pane so rows never wrap.
        value_width = min(
            max(len(value) for _label, value, _tag in rows),
            20,
            max(_MAX_TABLE_WIDTH - label_width - 2, 8),
        )
        segments: list[tuple[str, str]] = [
            ("PROPERTY".ljust(label_width) + "  VALUE\n", "bold"),
            ("-" * label_width + "  " + "-" * value_width + "\n", "dim"),
        ]
        for label, value, tag in rows:
            segments.extend(
                [
                    (label.ljust(label_width) + "  ", "dim"),
                    (f"{value}\n", tag),
                ]
            )
        return segments

    @staticmethod
    def _diagnostic_segments(smart, transport: str | None) -> list[tuple[str, str]]:
        diagnostics = _critical_diagnostics(smart, transport)
        if not diagnostics:
            return []
        ident_width = max(len(ident) for ident, _name, _value, _fault in diagnostics)
        name_width = max(len(name) for _ident, name, _value, _fault in diagnostics)
        segments: list[tuple[str, str]] = [("\nCritical SMART diagnostics:\n", "bold")]
        for ident, name, value, fault in diagnostics:
            tag = "warning" if fault else ""
            segments.append(
                (f"  {ident:<{ident_width}}  {name:<{name_width}} {value}\n", tag)
            )
        return segments

    @staticmethod
    def _finding_segments(findings) -> list[tuple[str, str]]:
        if not findings:
            return []
        segments: list[tuple[str, str]] = [("\nFindings:\n", "bold")]
        for finding in findings:
            mark = _SEVERITY_MARK.get(finding.severity.value, "-")
            tag = finding.severity.value if finding.severity.value in _SEVERITY_COLOR else ""
            segments.append((f"  {mark} {finding.message}\n", tag))
        return segments

    def _detail_segments(self, report: HealthReport) -> list[tuple[str, str]]:
        device = report.device
        smart = report.smart

        # SMART health check at the top of the pane, aligned normally.
        smart_health = _tri_state(smart.smart_passed) if smart.available else "-"
        segments: list[tuple[str, str]] = [
            ("SMART health  ", "dim"),
            (f"{smart_health}\n", ""),
            ("\n", ""),
        ]
        segments.extend(self._table_segments(self._detail_rows(device, smart)))
        segments.extend(
            [
                ("\n", ""),
                ("Health: ", "dim"),
                (
                    f"{health_text(report)}  ({report.status.value})\n",
                    report.status.name.lower(),
                ),
            ]
        )
        segments.extend(self._diagnostic_segments(smart, device.transport))
        segments.extend(self._finding_segments(report.findings))
        return segments

    # about
    def _show_about(self) -> None:
        tk = self._tk
        ttk = self._ttk
        about = tk.Toplevel(self.root)
        about.title("About")
        about.transient(self.root)
        about.resizable(False, False)

        frame = ttk.Frame(about, padding=16)
        frame.pack(fill=tk.BOTH, expand=True)

        ttk.Label(frame, text=APP_NAME, font=("TkDefaultFont", 12, "bold")).pack(anchor=tk.W)
        ttk.Label(frame, text=f"Version {APP_VERSION}").pack(anchor=tk.W, pady=(2, 12))

        import tkinter.font as tkfont

        rows = (
            ("Developer", APP_DEVELOPER, None),
            ("E-mail", APP_EMAIL, f"mailto:{APP_EMAIL}"),
            ("Repository", APP_REPO, APP_REPO),
        )
        link_font = tkfont.nametofont("TkDefaultFont").copy()
        link_font.configure(underline=True)
        about._link_font = link_font  # keep reference while dialog is open

        grid = ttk.Frame(frame)
        grid.pack(fill=tk.X)
        for row, (label, value, url) in enumerate(rows):
            ttk.Label(grid, text=f"{label}:", foreground="#7f8c8d").grid(
                row=row, column=0, sticky=tk.W, padx=(0, 10), pady=1
            )
            if url:
                value_label = ttk.Label(
                    grid,
                    text=value,
                    foreground="#1a73e8",
                    font=link_font,
                    cursor="hand2",
                )
                value_label.bind(
                    "<Button-1>",
                    lambda _event, target=url: webbrowser.open(target),
                )
            else:
                value_label = ttk.Label(grid, text=value)
            value_label.grid(row=row, column=1, sticky=tk.W, pady=1)

        ttk.Button(frame, text="Close", command=about.destroy).pack(anchor=tk.E, pady=(16, 0))

        about.bind("<Escape>", lambda _event: about.destroy())

        # Center the dialog over the main window.  The window manager positions
        # the *outer* frame, so measure the decoration offset and compensate.
        about.update_idletasks()
        width = about.winfo_reqwidth()
        height = about.winfo_reqheight()
        target_x = self.root.winfo_rootx() + (self.root.winfo_width() - width) // 2
        target_y = self.root.winfo_rooty() + (self.root.winfo_height() - height) // 2
        target_x, target_y = max(target_x, 0), max(target_y, 0)
        about.geometry(f"+{target_x}+{target_y}")
        about.update()
        deco_x = about.winfo_rootx() - target_x
        deco_y = about.winfo_rooty() - target_y
        about.geometry(f"+{max(target_x - deco_x, 0)}+{max(target_y - deco_y, 0)}")

        about.grab_set()
        about.focus_set()

    # auto refresh
    def _schedule_auto_refresh(self) -> None:
        self._cancel_auto_refresh()
        if self._auto_refresh:
            self._after_id = self.root.after(int(self.interval * 1000), self._auto_tick)

    def _cancel_auto_refresh(self) -> None:
        if self._after_id is not None:
            self.root.after_cancel(self._after_id)
            self._after_id = None

    def _auto_tick(self) -> None:
        self.refresh()
        self._schedule_auto_refresh()

    def _on_close(self) -> None:
        self._cancel_auto_refresh()
        self.root.destroy()


def run_gui(
    *,
    use_smart: bool = True,
    include_loops: bool = False,
    interval: float = 5.0,
    device_type: str | None = None,
    selector: Callable[[list[Device]], list[Device]] | None = None,
) -> int:
    """Launch the desktop window. Returns a process exit code."""
    try:
        import tkinter as tk
    except ImportError:
        print(
            "tkinter is not available in this Python build; install python3-tk.",
            file=sys.stderr,
        )
        return 1

    try:
        # Pin the window class so desktop environments (GNOME) can match the
        # running window to the installed .desktop launcher and show its icon.
        root = tk.Tk(className="nvme-health-checker")
    except tk.TclError as exc:
        print(f"Cannot open a display for the GUI: {exc}", file=sys.stderr)
        return 1

    GuiApp(
        root,
        use_smart=use_smart,
        include_loops=include_loops,
        interval=interval,
        device_type=device_type,
        selector=selector,
    )
    root.mainloop()
    return 0
