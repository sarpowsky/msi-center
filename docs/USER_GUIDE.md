# MSI Center User Guide

MSI Center is a modular control center for MSI laptops on Arch Linux and Arch-based
distributions (CachyOS, Manjaro, EndeavourOS, ...). A single root daemon
(`msi-centered`) owns hardware access; the CLI (`msi-center`) and PyQt6 GUI
(`msi-center-gui`) are unprivileged D-Bus clients.

> **Reference hardware note:** on the development Katana 15 B12VGK (`MS-1585`),
> `msi-ec` 0.19 accepts EC firmware `1585EMS2.111` and the EC modules (performance,
> battery limit, system controls) are available. Older `msi-ec` builds such as 0.12
> reject this firmware; update the driver if `doctor` reports it as unsupported.
> Hardware writes are not fully validated yet, and no fan-curve profile ships for this
> board (see `docs/RELEASE.md`).

## Installation

### Arch / AUR

Once `msi-center` is published to the AUR (release `1.3.0` package artifacts are
prepared in `packaging/arch/`; publication is a maintainer release step), install it
with an AUR helper or:

```bash
git clone https://aur.archlinux.org/msi-center.git
cd msi-center
makepkg -si
```

### Build the package locally from a checkout (before AUR publication)

The PKGBUILD's default `source=` points to the GitHub release asset
`https://github.com/sarpowsky/msi-center/releases/download/v1.3.0/msi-center-1.3.0.tar.gz`
with its pinned sha256 in `packaging/arch/PKGBUILD`. With the asset online,
`makepkg -si` in `packaging/arch/` is enough. To build without it, make the reproducible
tarball from the annotated `v1.3.0` tag and override the source locally:

```bash
# from the msi-center git checkout (requires the v1.3.0 tag)
scripts/build-release-tarball.sh 1.3.0 v1.3.0 /tmp/msi-center-1.3.0.tar.gz
mkdir -p /tmp/msi-center-pkg && cp -r packaging/arch/* /tmp/msi-center-pkg/
cp /tmp/msi-center-1.3.0.tar.gz /tmp/msi-center-pkg/
cd /tmp/msi-center-pkg
# Override only source= so makepkg verifies the local tarball against the pinned sha256
sed -i 's|^source=.*|source=("msi-center-1.3.0.tar.gz")|' PKGBUILD
# Use the system Python; pyenv/conda shims in PATH break the build
PATH=/usr/bin:/bin makepkg -si
```

The tarball intentionally excludes `packaging/` (so its contents do not contain the
self-referential PKGBUILD checksum), is deterministic for a fixed tag, and matches the
uploaded release asset byte-for-byte. Alternatively, for development use the source
install (`pip install -e '.[dev]'`) below. AUR publication remains pending until the
release asset is live.

The package installs:

- Python package and commands `msi-center`, `msi-centered`, `msi-center-gui`;
- `/usr/lib/systemd/system/msi-centered.service`;
- `/usr/share/dbus-1/system.d/org.msicenter.conf`;
- `/usr/share/polkit-1/actions/org.msicenter.policy`;
- `/usr/lib/udev/rules.d/70-msi-center.rules` (`uaccess` only; numbered before
  systemd `73-seat-late.rules` so uaccess ACLs actually apply);
- `/etc/msi-center/config.toml` (pacman backup file, admin-owned read-only defaults);
- desktop entry and icon under `/usr/share`.

The package never deletes files it does not own (see migration below).

### Updating

Press **Check for updates** in the sidebar of the desktop app. If GitHub has a newer
release, the app downloads its PKGBUILD, builds the package as your user (makepkg checks
the pinned source checksum), asks for the system password, runs `pacman -U` and restarts
`msi-centered` if it is running. Then press **Restart MSI Center**. GitHub is contacted
only when you press the button.

This needs `base-devel`, `python-build`, `python-installer`, `python-setuptools` and a
polkit authentication agent (desktop environments include one). It works only for a copy
installed with pacman; version 1.2.1 is the first with the button.

### From source (development)

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/python -m pytest
.venv/bin/msi-center --version
```

Optional extras: `gui = ["PyQt6>=6.6"]`, `lighting = ["hidapi>=0.14"]`.

### Enable the daemon

```bash
sudo systemctl enable --now msi-centered
systemctl status msi-centered
```

`msi-centered` is a `Type=dbus` system service on `org.msicenter.Daemon`.

## `msi-ec` setup for EC features

Performance modes, battery charge limit/Super Battery, EC-exposed system controls and
experimental fan curves depend on the `msi-ec` kernel driver.

1. Install an `msi-ec` package (`msi-ec-dkms-git` or a kernel with an upstream-compatible
   driver) and make sure it loads (`sudo modprobe msi-ec` or
   `/etc/modules-load.d/msi-ec.conf`).
2. Run `msi-center doctor` to check `msi_ec_ready` or reason codes such as
   `msi_ec_unsupported_firmware`, `msi_ec_no_device`, `msi_ec_attributes_missing`.
3. Never force a similar-looking EC configuration: different EC memory maps can write
   the wrong registers. Contribute EC firmware data to upstream `msi-ec` instead.

On the reference `MS-1585` Katana the installed older `msi-ec` build currently rejects
the firmware; the `system_controls` module is therefore unavailable on that machine
(neither msi-ec toggles nor `msiacpi::kbd_backlight` exist while `msi-ec` rejects the
firmware). Upstream `msi-ec` main 0.19 matches the `1585EMS2.1` family (expected to
cover this board if its unconfirmed EC firmware is `1585EMS2.1xx`); updating via normal
package channels and re-running `msi-center doctor` is the safe next step (see
`docs/RELEASE.md`).

## CLI quick reference

```bash
msi-center status [--json]
msi-center doctor [--json] [--dump]
msi-center module list
msi-center module schema performance
msi-center module state battery
msi-center module set performance shift_mode=turbo cooler_boost=on
msi-center module set battery charge_limit=70
msi-center module set system_controls webcam=off fn_key=right
msi-center lighting get|set|off|presets
msi-center profile list|show|apply|save|import|export|delete
msi-center automation show|set
msi-center restore show|set|clear|status
```

- `msi-center lighting set --preset rainbow` / `--effect wave --colors "#ff0000" 0000ff`
  control the 4-zone Katana RGB controller; `--save` also saves to keyboard flash.
- `msi-center profile save gaming profile.toml` and `profile export gaming` handle
  schema-versioned TOML profiles; import/export is also available in the GUI.
- Experimental settings require administrator authorization
  (`org.msicenter.experimental`, `auth_admin_keep`).

## GUI

Launch `msi-center-gui`. If the daemon is not running, the window says how to start it
and connects by itself once it runs.

- **Dashboard:** the laptop's cooler with CPU and GPU temperature and fan speed, a
  five-minute history, performance controls and battery. The pipes go from grey to red as
  they get hotter. The drawing is a schematic; the real pipe layout differs between
  models. The history marks each change of performance mode, fan mode or Cooler Boost, so
  you can see its effect. Below the cooler, the memory modules, the drive and the battery
  fill up with their use or charge. Memory does not count caches, and storage is the file
  system with your home folder. **All sensors and system details** lists every reading; hover
  over a value to see its source. A stopped GPU shows no reading. **System checks** holds
  optional security and setup notes from `msi-center doctor` (for example an old
  world-writable udev rule); current problems still show at the top of the page.
- **Busiest apps**, on the Dashboard, shows the five apps using the most CPU, memory or GPU.
  CPU is a share of the whole processor; memory leaves out what programs share. **Close**
  asks the app to quit, after a question; it never forces it. System processes and your
  desktop session have no Close button. Apps and the GPU are read only while the Dashboard
  or the Apps page shows. GPU readings need an NVIDIA GPU and `nvidia-smi` (package `nvidia-utils`). A
  sleeping GPU is never woken. On battery, a GPU that can sleep is not queried; the
  Dashboard names your apps that have it open instead.
- **Apps:** all running apps with their CPU, memory and GPU use. Click a column to sort by
  it, or type to search. **Your apps** leaves out system services and the kernel;
  **Everything** lists them too. Select an app and press **Close app** to ask it to quit.
  Hover over an app to see its process number and how many processes it has.
- The fans in the drawing turn only while the window is active. **Reduce motion**, under
  **All sensors and system details**, stops them and the sliding switches.
- **Performance:** performance mode, fan mode, Cooler Boost and, underneath, the
  experimental fan curve. While fan curves are off, the page says how an administrator can
  turn them on.
- **Battery:** charge level, health, charge limit and Super Battery.
- **Lighting:** click a zone on the keyboard drawing, or choose **All zones**, then pick a
  color and an effect. **Apply** lasts until the keyboard loses power. **Apply and save**
  also stores it in the keyboard. The keyboard cannot report its colors, so the page shows
  a draft and what was last sent. Keyboard brightness is here too and applies right away:
  on RGB keyboards it dims the colors sent to the keyboard, while the draft keeps the
  full colors so raising brightness restores them.
- **System Controls:** Fn and Windows key sides, webcam and other laptop switches.
- **Profiles & Automation:** apply, delete (with undo), export and import profiles, save
  the current settings as a profile, choose profiles for AC, battery and desktop power
  modes, and the profile restored at startup.

Switches, modes, brightness and the charge limit are written as soon as you change them.
The page then shows the value read back from the laptop. If a write fails, the control
returns to the real value and the page explains why. If permission is denied, you can try
again or cancel. Lighting, fan curves, automation rules and startup restore wait for their
own button.

The GUI requires PyQt6; `msi-center-gui --version` works without it and missing PyQt6
prints an install hint.

## Modules and feature matrix

| Module | What it does | Backend | Availability |
|---|---|---|---|
| **Dashboard (`system`)** | Live temperatures/fans, battery health, current performance state, device/firmware info, doctor warnings | DMI, hwmon (`msi_wmi_platform`), msi-ec, power_supply, `/proc` | Read-only; telemetry works on reference Katana |
| **Lighting (`lighting`)** | 4-zone Katana RGB protocol: steady/breathing/color cycle/wave/off, speed/direction, brightness via colour dimming in the GUI, save flash; state cached/unverified | hidraw `1462:1601` + hidapi | Available when controller/node present (reference Katana) |
| **Performance (`performance`)** | Runtime shift/fan mode enums, Cooler Boost, read-back verification, Super Battery warning | `msi-ec` sysfs | Requires working `msi-ec` (M3.5 on reference) |
| **Battery (`battery`)** | Charge limit (`charge_control_end_threshold`, start derived `end-10`), Super Battery, health/status, TLP/PPD warnings | power_supply, `msi-ec` | Requires threshold or working `msi-ec` (M3.5 on reference) |
| **System Controls (`system_controls`)** | Webcam, webcam block, Fn/Win side, USB power share, single-colour keyboard backlight brightness (RGB brightness is on the Lighting page) | `msi-ec` sysfs, leds | Requires `msi-ec`; LED backlight where a `*::kbd_backlight` LED exists |
| **Fan & Thermal (`fan_thermal`)** | Experimental board-profiled EC fan curves via `ec_sys`, off by default | `ec_sys` debugfs io + verified board profile | Explicitly opt-in only; no offsets ship for MS-1585 |
| **Profiles & Automation** | Schema-versioned profiles, TOML import/export, auto-switch on AC/battery/PPD, manual override, boot/resume restore | Core stores/daemon | Always available as core feature |

## Profiles, automation and restore examples

```bash
# Export/edit/import a profile
msi-center profile save gaming gaming.toml
msi-center profile apply gaming
msi-center profile export gaming --output gaming-export.toml
msi-center profile import gaming-copy gaming-export.toml

# Auto-switch rules (stored in /var/lib/msi-center/automation.toml)
msi-center automation set --on-ac gaming --on-battery balanced
msi-center automation set --ppd-power-saver balanced --ppd-performance gaming
msi-center automation show

# Boot/resume restore (stored in /var/lib/msi-center/state.json)
msi-center restore set --profile quiet --modules '{"battery": {"charge_limit": 70}}'
msi-center restore status
msi-center restore clear   # return to /etc admin fallback
```

Applying a profile uses fixed order `performance → battery → system_controls → lighting
→ fan_thermal` (then alphabetical), skips unavailable/invalid capabilities with warnings,
reports partial errors and never claims unverified success. Auto-switch rules win over
boot/resume restore when both are configured; manual profile applies override the current
trigger until it changes (configurable with `[automation] manual_override = false`).

## Configuration and state paths

| Path | Purpose |
|---|---|
| `/etc/msi-center/config.toml` | Admin-owned read-only defaults: `[daemon] log_level`, `[boot] fallback_profile`, `[automation] manual_override`, `[experimental] fan_curves` (default false). Never written by the daemon. |
| `/var/lib/msi-center/state.json` | Daemon state: active profile, API-set boot restore, last daemon-persisted settings |
| `/var/lib/msi-center/profiles/*.toml` | Custom profiles (`schema_version = 1`); built-in `balanced`/`quiet`/`max` are read-only placeholders |
| `/var/lib/msi-center/automation.toml` | Auto-switch rules (`on_ac`, `on_battery`, optional `on_ppd_profile`) |
| `/run/msi-center/daemon.lock` | Single-instance daemon lock |

## Troubleshooting (`doctor`)

Start with:

```bash
msi-center doctor
msi-center doctor --json --dump   # always redacted; safe to attach to a bug report
```

Common findings and fixes:

- `msi_ec_unsupported_firmware` — `msi-ec` rejects the EC firmware; EC features stay
  unavailable. Track/contribute upstream `msi-ec` support (M3.5); do not force another
  board's config. Basic telemetry still works via `msi_wmi_platform` hwmon.
- `ec_sys_write_support` / `ec_sys_write_support_configured` (e.g. via `isw`) — high
  severity raw EC write path available to other tools; remove `options ec_sys
  write_support=1` unless intentionally using experimental fan curves with a verified
  profile.
- `legacy_udev_rule` / `legacy_install` — old `msi-katana-rgb` files; run
  `sudo msi-center migrate-katana-rgb`.
- `hidraw_world_writable` — replace `MODE="0666"` rules with the provided `uaccess` rule.
- `competing_tool_installed` / `competing_tool_running` — competing writers detected;
  avoid running them alongside the daemon.
- `power_manager_present` / `power_manager_overlap` — TLP and/or power-profiles-daemon
  present; both can manage battery/PPD profiles. See conflicts below.
- `battery_charge_threshold_missing` — no system battery exposes charge thresholds and
  `msi-ec` support is missing/unsupported.
- `msi-center status` — prints daemon/device telemetry and `msi-ec` attributes; exits 1
  with a `systemctl enable --now msi-centered` hint if the daemon is unreachable.
- `journalctl -u msi-centered -b` — daemon logs (structured, no secrets).

## Conflicts with other tools

- **MControlCenter / `mcontrolcenter`** — also writes `msi-ec`; running both can fight
  over modes. Uninstall or stop it while using `msi-center`.
- **`isw` + `ec_sys write_support=1`** — exposes raw EC writes system-wide; `doctor`
  flags it high. Remove unless you accept the risk for experimental fan curves.
- **TLP and `power-profiles-daemon`** — may also set charge thresholds/PPD profiles;
  `msi-center` warns when they are present. Avoid configuring overlapping rules.
- **OpenRGB** — can claim the RGB HID controller; stop/avoid while using Lighting.
- **`msi-perkeyrgb`** — targets SteelSeries per-key keyboards, not the Katana
  `1462:1601` controller, so it is not treated as a conflict for this device.
- **Old `msi-katana-rgb`** — `doctor` flags its legacy `MODE="0666"` rule and `/opt`
  install; migrate explicitly (below).

## Migration from `msi-katana-rgb`

The Lighting module carries forward the old controller's features (4-zone RGB, effects,
presets, save-to-flash). The `msi-center` package never deletes files it does not own.
To migrate:

1. Install `msi-center` and enable `msi-centered`.
2. Run `msi-center doctor` — it flags `/etc/udev/rules.d/99-msi-katana-rgb.rules`
   (`MODE="0666"`), `/opt/msi-katana-rgb`, `/usr/local/bin/msi-katana-rgb` and the
   legacy desktop entry.
3. Run `sudo msi-center migrate-katana-rgb` (asks for confirmation, or `--yes`). It
   removes only those allowlisted legacy paths (symlinks unlinked without touching
   targets) and reloads udev rules so the old world-writable rule never stays alongside
   the new `uaccess` rule.
4. Use `msi-center-gui` or `msi-center lighting ...`; old RGB settings are not imported
   because the HID protocol is write-only, but profiles can be recreated and saved.

## Experimental fan curves (`fan_thermal`)

`fan_thermal` is disabled by default and ships **no** EC offsets for `MS-1585`. Enabling
requires all of:

1. An administrator setting `[experimental] fan_curves = true` in
   `/etc/msi-center/config.toml` and restarting the daemon.
2. A hardware-verified `[fan_curve]` board profile matching the exact `board_name` and
   included `bios_versions`/`ec_fw_versions`.
3. `ec_sys` loaded with `write_support=1` and `/sys/kernel/debug/ec/ec0/io` accessible.
4. Polkit admin authorization (`org.msicenter.experimental`, `auth_admin_keep`) when
   applying a custom curve. Reverting to `mode = auto` only needs normal apply
   authorization.

Wrong EC values can overheat or damage hardware. **Reset:** apply `mode = auto`
(`msi-center module set fan_thermal mode=auto`), set `fan_curves = false` and
**restart** the daemon (SIGHUP only rescans; config is read at startup), remove
`fan_thermal` from boot restore and auto-switch profiles (they can re-apply session-only
settings), and if needed do a **full power-off / EC reset** (a warm reboot may not reset
EC RAM). The daemon also reverts to auto on failed/mismatched writes and attempts a
best-effort auto revert on clean shutdown; a crash or forced kill can leave the last
state active until power-off/EC reset. See README "Board profiles and contribution
workflow" for contributing verified offsets.

## Contributing a board profile

Board profiles live in `src/msi_center/data/boards/<board>.toml` and are metadata only;
runtime probing remains authoritative. Attach a redacted
`msi-center doctor --dump --json` report and describe the model, BIOS/EC firmware, kernel
and tested features. Add a test fixture or captured report for every shipped profile.
Never include DMI serial/UUID or `HID_UNIQ` in reports.
