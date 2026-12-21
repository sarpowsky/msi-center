# Changelog

All notable changes to MSI Center are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/) and versions follow SemVer; daemon D-Bus
API versioning is separate (currently **daemon API v1**, interface
`org.msicenter.Daemon1`).

## [Unreleased]

### Changed

- Post-1.0 release polish (M7 audit fixes): Arch CI/packaging validation (valid
  `mypy` package, non-root builder for pytest/makepkg), udev `uaccess` rule renamed to
  `70-msi-center.rules` (runs before systemd seat-late), polkit/dbus/hicolor-icon-theme
  package dependencies, `check()` with checkdepends, desktop integration
  (`HardwareSettings` category + `setDesktopFileName`), status payload `api_version`,
  and documentation corrections.
- Release execution (2026-12-21): local git repository initialized with annotated local
  `v1.0.0` tag (not pushed); deterministic release source tarball builder
  (`scripts/build-release-tarball.sh`, excludes AUR packaging to avoid a
  self-referential checksum); `PKGBUILD`/`.SRCINFO` source switched to the GitHub
  release asset URL with its real reproducible sha256 pinned (asset upload pending);
  packaging tests updated for release-tarball runs and M3.5 upstream `msi-ec` 0.19
  investigation documented.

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
- **M7 Packaging/docs:** production Arch `PKGBUILD`, `.SRCINFO` and install script,
  desktop entry and icon, user guide, release/versioning checklist, changelog,
  migration notice, issue templates, and Arch CI packaging validation.
- Logical audits 1–8 findings fixed test-first (`docs/AUDIT.md`).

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
  older `msi-ec` DKMS build `r580.ecd3fbd` (0.12), which rejects the firmware; upstream
  `msi-ec` main 0.19 now matches the `1585EMS2.1` family via truncated firmware matching
  (PR #759 merged; open issue #922), but it was not installed or hardware-validated
  here. M4 Performance/Battery, M6 `system_controls` and experimental `fan_thermal`
  are verified against fake sysfs/injected fixtures but not on real EC hardware for
  that board. No unverified fan-curve offsets are shipped.
- Physical Katana Lighting HID write/flash save and root-level systemd unit end-to-end
  tests are still pending real hardware/root verification.
- Local-only release state: annotated `v1.0.0` tag and commits exist only in the local
  repository (no remote/push); the reproducible release tarball and pinned sha256 are
  prepared, but the exact asset upload to GitHub, GitHub Actions run/release notes, AUR
  publication, `namcap` observation and a clean-machine package install/upgrade/uninstall
  test remain maintainer release steps.
