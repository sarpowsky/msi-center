# Changelog

All notable changes to MSI Center are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/) and versions follow SemVer; daemon D-Bus
API versioning is separate (currently **daemon API v1**, interface
`org.msicenter.Daemon1`).

## [Unreleased]

## [1.3.0] - 2026-12-24

The daemon and its D-Bus API v1 are unchanged.

### Added

- The Dashboard lists the five busiest apps by CPU, memory or GPU use. Processes of one
  program count as one app. Your own apps can be closed from the list after a question;
  system processes, the desktop session and what started MSI Center cannot.
- A new **Apps** page lists everything that runs, with CPU, memory and GPU use. It can be
  sorted and searched, and shows either your own apps or all processes of the system.
- The Dashboard shows the load, graphics memory and power of an NVIDIA GPU. It never wakes
  a sleeping GPU. On battery it does not query a GPU that is able to sleep, and names your
  apps that have it open instead.

## [1.2.1] - 2026-12-24

The daemon and its D-Bus API v1 are unchanged. 1.2.0 and older have no update button, so
this version has to be installed by hand once.

### Added

- **Check for updates** in the sidebar looks for a newer GitHub release and installs it
  with one press: it builds the released package, asks for the system password, installs
  it with pacman and restarts a running daemon. The app contacts GitHub only when the
  button is pressed. Copies not installed with pacman are pointed to the releases page.

## [1.2.0] - 2026-12-24

The daemon and its D-Bus API v1 are unchanged. This is the first version published on
GitHub. The desktop app was tested with fake data and on a private bus, not with
automated tests against real hardware.

### Added

- The Dashboard shows CPU load, memory use, storage use and battery as drawn parts below
  the cooler. Memory and storage fill up as they are used and take the colour of their
  temperature. The desktop app reads load, memory and storage itself, without privileges;
  the daemon is unchanged.

### Fixed

- Keyboard brightness on the RGB keyboard now dims the zone colours sent over HID,
  instead of writing the EC backlight that does not affect RGB models. The lighting
  page keeps the full-colour draft while the preview and the bytes sent are dimmed;
  the EC backlight remains the fallback for single-colour keyboards.
- The Dashboard no longer opens with a warning box for routine security and setup
  findings (EC write support, world-writable hidraw, legacy udev rule). They stay
  available, counted, under **System checks**. Warnings about current problems remain
  at the top.
- The Dashboard fits the smallest window with large text.

## [1.1.0] - 2026-12-23

The daemon and its D-Bus API v1 are unchanged in this release. The desktop app was
tested with fake data and on a private bus, not against real hardware.

### Changed

- Redesigned desktop app. The Dashboard draws the laptop's cooler: heat pipes take the
  colour of the CPU and GPU temperature and the fans turn with their reported speed.
  Performance controls and battery are below it; duplicate and empty sensor channels
  moved to **All sensors and system details**.
- Settings use fitting controls (switches, steps, sliders) with plain names, and apply as
  soon as they change. The value read back is shown, so a failed write moves the control
  back. Lighting, fan curves and automation rules still wait for an explicit button.
- Lighting is painted on a drawing of the keyboard, together with keyboard brightness.
- Fn and Windows key sides are one choice. Changing only one of them was always rejected.
- The experimental fan curve is part of the Performance page and has a point editor.
- The window opens without the daemon, says how to start it, and reconnects by itself,
  also after a daemon restart.
- The app follows the desktop's light or dark scheme and font size.

### Added

- **Save current settings** creates a profile from the GUI.
- Deleting a profile can be undone.
- The five-minute temperature history marks when the performance mode, fan mode or Cooler
  Boost changed, also when a key or an automation rule changed it.
- **Reduce motion** keeps the drawing and the switches still. The choice is stored in
  `~/.config/msi-center/gui.conf`.

### Removed

- The one-click **Turn Off** lighting button. Choose the **Off** effect instead.

## [1.0.1] - 2026-12-23

`v1.0.0` was only ever tagged locally and must not be published: its package `check()`
fails on Python 3.14, the current Arch interpreter.

### Fixed

- `msi-ec` fan readings are labelled `RPM` with driver 0.19 and newer, which report RPM
  instead of percent. Older drivers keep `%`.
- Daemon JSON input now has an explicit nesting limit (32 levels) instead of relying on
  the interpreter's recursion error, which Python 3.14 no longer raises at such depths.
  This also fixes the package `check()` failure on Python 3.14.
- Deeply nested profile TOML is reported as a validation error instead of an internal error.
- Plugging or unplugging the charger while a profile is being applied no longer leaves the
  wrong auto-switch profile active.

### Verified on hardware (MS-1585, EC firmware `1585EMS2.111`)

- `msi-ec` 0.19 (`r758.92102fc`) loads, and `doctor` reports `msi_ec_ready`.
- The installed package runs as a hardened systemd service with read-only status,
  telemetry and module state. Hardware writes are still not validated.

## [1.0.0] - 2026-12-21

### Added

- **M1 read-only core:** DMI identity without serials/UUIDs, `msi-ec`/`ec_sys`/hwmon
  (including `msi_wmi_platform`)/power_supply/leds/hidraw probes, board profile
  metadata, `doctor` findings with redacted dump, `status` CLI, fake-sysfs harness.
- **M2 daemon/D-Bus foundation:** `msi-centered` systemd daemon with lock, graceful
  shutdown/SIGHUP, udev/logind watchers, typed settings schema/validation, transactional
  state store, schema-versioned profile store, automation store, admin config, raw
  `dbus-fast` JSON D-Bus API with Polkit authorization, signal owner verification,
  async CLI client.
- **M3 Lighting:** 4-zone Katana RGB protocol/driver parity (64-byte reports, 13
  keyframes, flash save), write-only cached/unverified state, Lighting CLI and PyQt6
  page, explicit legacy `msi-katana-rgb` migration command and udev `uaccess` rule.
- **M4 Performance/Battery/Dashboard:** runtime msi-ec shift/fan modes, Cooler Boost,
  battery charge limit with derived start (`end-10`), Super Battery, health summary,
  read-only Dashboard telemetry, dominant-light/polling with throttled signals,
  schema-driven module CLI/GUI pages.
- **M5 Profiles & Automation:** schema-versioned TOML profiles, built-in read-only
  placeholders, TOML import/export over D-Bus/CLI/GUI, Lighting profile section, fixed
  cross-module apply order with partial failures, auto-switch rules
  (`on_ac`/`on_battery`/`on_ppd_profile`) with PPD watcher and configurable manual
  override, bounded boot/resume restore with degraded status/pending-only capped
  retries, active profile flag, `automation`/`restore` CLI and GUI page.
- **M6 Advanced controls:** dynamic `system_controls` (webcam, webcam block, Fn/Win
  side, USB power share, LED keyboard backlight) with read-back validation;
  experimental board-profiled `ec_sys` `fan_thermal` curves behind admin config +
  Polkit `auth_admin_keep`, monotonic/range/`min_top_fan` validation, bounded EC byte
  backend, auto-first/verify/manual-last writes with failure revert and clean-shutdown
  auto revert, firmware-matched exact-board verified profiles (no offsets ship for
  MS-1585), `curve` schema/CLI/GUI editing with risk notice.
- **M7 Packaging/docs & release execution:** production Arch `PKGBUILD`, `.SRCINFO`
  and install script, desktop entry (`HardwareSettings` category + Wayland
  `setDesktopFileName`) and icon, udev `uaccess` rule (`70-msi-center.rules`, running
  before systemd `73-seat-late.rules`), polkit/dbus/hicolor-icon-theme dependencies,
  `check()` with `checkdepends`, user guide, release/versioning checklist, changelog,
  migration notice, issue templates, Arch CI packaging validation (valid `mypy`
  package and non-root builder), deterministic umask-independent release source
  tarball builder (`scripts/build-release-tarball.sh`, excluding `packaging/` to avoid
  a self-referential checksum), `PKGBUILD`/`.SRCINFO` pinned to the GitHub release
  asset URL and real sha256, and local git repository with annotated `v1.0.0` tag.
- Logical audits 1–10 findings fixed test-first (`docs/AUDIT.md`).

### Changed

- App/package version bumped to `1.0.0`; daemon API remains version `1`.
- `msi-center profile/automation/restore/module` CLI and PyQt6 pages cover all release
  modules; unavailable/experimental features report honest reasons and risk notices.

### Fixed

- Hardened validation, Polkit gates (including experimental settings in referenced
  profiles), async operation serialization, D-Bus signal sender verification, restore/
  auto-switch precedence, pending restore retry safety, fan-curve write/revert ordering,
  PPD owner lifecycle, state read-back honesty and reference-hardware documentation.

### Known limitations

- **M3.5 pending hardware validation:** the reference Katana (`MS-1585`) still runs the
  older `msi-ec` DKMS build `r580.ecd3fbd` (0.12), which rejects the firmware; its exact
  EC firmware string has not been read (no raw EC access). If the board's EC firmware
  is in the `1585EMS2.1xx` family (presumed from upstream issue #922 on the same model,
  unconfirmed on this machine), upstream `msi-ec` main 0.19's truncated `1585EMS2.1`
  match (PR #759 merged; open issue #922) should accept it once updated via normal
  package channels, but it has not been installed or hardware-validated here. M4
  Performance/Battery, M6 `system_controls` and experimental `fan_thermal` are verified
  against fake sysfs/injected fixtures but not on real EC hardware for that board. No
  unverified fan-curve offsets are shipped.
- Physical Katana Lighting HID write/flash save and root-level systemd unit end-to-end
  tests are still pending real hardware/root verification.
- Local-only release state: annotated `v1.0.0` tag and commits exist only in the local
  repository (no remote/push); the reproducible release tarball and pinned sha256 are
  prepared, but the exact asset upload to GitHub, GitHub Actions run/release notes, AUR
  publication, `namcap` observation and a clean-machine package install/upgrade/uninstall
  test remain maintainer release steps.
