# NVMe / SSD / HDD / USB Health Checker

An HDSentinel-style disk health checker for Linux. It discovers NVMe, SATA
SSD, HDD and USB drives, reads their SMART data, and scores each one from
100 % down, so you can see at a glance which drive needs attention.

Three front-ends share the same scanning engine:

- **`scan` / `list` / `info`** — non-interactive CLI (colourised tables or JSON).
- **`tui`** — a live, auto-refreshing terminal dashboard (needs `rich`).
- **`gui`** — a desktop window built on Tkinter (standard library only).

![NVMe / SSD / HDD / USB Health Monitor GUI showing device table, SMART info, and critical diagnostics](screenshot.png)

## Prerequisites

Required:

- **Linux** with the `lsblk` utility (part of `util-linux`) for device
  discovery. Discovery works unprivileged.
- **Python 3.10+**.
- **smartmontools** (`smartctl`) for reading SMART health data:
  - Fedora / RHEL: `sudo dnf install smartmontools`
  - Debian / Linux Mint / Ubuntu: `sudo apt install smartmontools`
  - Arch Linux: `sudo pacman -S smartmontools`

Optional:

- **`rich`** (`pip install rich`, or the `tui` extra) — required only for the
  `tui` command.
- **Tk** — required only for the `gui` command. Most Python builds already
  include it; if not, install it for your distro, e.g. on Debian/Ubuntu:
  `sudo apt install python3-tk`.

> **Root / sudo.** Reading SMART data usually requires root. Without it, device
> discovery still works but health data may be missing. Use `sudo` for real
> SMART reads:
>
> ```bash
> sudo nvh scan
> ```

## Installation

From the repository root:

```bash
# Editable install with the TUI extra (recommended for development)
pip install -e ".[tui]"
```

Or run it directly without installing:

```bash
python -m nvme_health scan
```

### Portable launcher

The repo ships a portable launcher, `./nvme-health-checker`. It finds the
project from its own (symlink-resolved) location, so it works from any working
directory without installing anything, and it re-runs itself under `sudo` so
SMART data can be read:

```bash
./nvme-health-checker
```

To also add it to your desktop's application grid (and give its window an icon
in the dock / alt-tab), install the bundled launcher and icon into your user
profile:

```bash
packaging/install-desktop.sh
```

This links the launcher onto your `PATH` (`~/.local/bin/nvme-health-checker`),
installs the icon theme from `assets/icons/hicolor/` (scalable SVG plus PNG
fallbacks) and the `.desktop` entry into `~/.local/share`, and refreshes the
caches. The `.desktop` file contains no absolute paths and matches the window
via `StartupWMClass=nvme-health-checker`; re-run the script if you move the
project folder.

## Usage

```bash
nvh [command] [options]
```

Commands:

| Command            | Description                                              |
| :----------------- | :------------------------------------------------------- |
| `scan`             | Scan all devices and print a health table (default).     |
| `list`             | List discovered devices without reading SMART.           |
| `info <device...>` | Show detailed SMART information for the given device(s). |
| `tui`              | Launch the live terminal dashboard.                      |
| `gui`              | Launch the desktop GUI.                                  |

Common options:

| Option                          | Description                                      |
| :------------------------------ | :----------------------------------------------- |
| `--json`                        | Emit machine-readable JSON instead of a table.   |
| `--no-smart`                    | Skip SMART queries (discovery only).             |
| `--all`                         | Include loop and other pseudo devices.           |
| `-d, --device PATH`             | Restrict the scan to a device path (repeatable). |
| `-t, --kind {nvme,ssd,hdd,usb}` | Restrict the scan to a device kind (repeatable). |
| `--device-type TYPE`            | Force `smartctl -d TYPE` for every device.       |
| `--interval SECONDS`            | TUI/GUI auto-refresh interval (default: 5).      |
| `--no-color`                    | Disable coloured output.                         |
| `-v, --verbose`                 | Also print per-device detail after the table.    |

Examples:

```bash
sudo nvh                       # scan everything, coloured table
sudo nvh scan --json           # machine-readable output for scripting
sudo nvh info /dev/nvme0n1     # detail for one drive
sudo nvh -t hdd scan           # only HDDs
sudo nvh tui                   # live terminal dashboard
sudo nvh gui                   # desktop window
```

## Exit codes

Useful when scripting:

| Code | Meaning                                       |
| :--- | :-------------------------------------------- |
| `0`  | All checked devices are OK.                   |
| `1`  | At least one device is in **WARNING** state.  |
| `2`  | At least one device is in **CRITICAL** state. |

## How health is scored

Every drive starts at 100 %. Signals (SMART self-assessment failures, NVMe
critical warnings, endurance used, available spare, media errors, reallocated
/ pending / uncorrectable sectors, UDMA CRC errors, etc.) subtract points:

- **≥ 70 %** — OK
- **40–69 %** — WARNING
- **< 40 %** — CRITICAL

Drives with no readable SMART data are reported as **UNKNOWN**.

## License

MIT.
