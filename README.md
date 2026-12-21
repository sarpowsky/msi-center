# MSI Center for Linux

A modular control center for MSI laptops on Arch Linux and Arch-based distributions
(CachyOS, Manjaro, EndeavourOS, ...).

> **Status:** M1 (read-only core), M2 (daemon/D-Bus foundation), M3 (Lighting module
> migration from `msi-katana-rgb`, CLI + PyQt6 GUI), M4 (Performance, Battery,
> Dashboard/System modules, telemetry polling, CLI/GUI pages), M5 (Profiles &
> Automation: schema-versioned profiles/TOML import-export, CLI/GUI profile management,
> Lighting profile section, auto-switch rules, bounded boot/resume restore) and M6
> (experimental board-profiled `ec_sys` fan curves behind admin config + Polkit,
> `system_controls` msi-ec toggles/LED backlight, board-profile contribution workflow)
> are implemented test-first; M7 packaging, desktop/icon assets, user/release docs,
> changelog, migration notice, issue templates and Arch CI packaging job are prepared
> (app/package version **1.0.0**, daemon API **v1**). Release execution also includes a
> local git repository with an annotated local `v1.0.0` tag (not pushed), a reproducible
> source tarball with its real sha256 recorded in `PKGBUILD`/`.SRCINFO`, and a documented
> M3.5 upstream `msi-ec` investigation. 440 passing tests, including M5–M7 audit fixes
> (Audits 7–10). Actual GitHub push/CI, release-asset upload, AUR publication, namcap
> package verification, clean-machine install/uninstall and hardware smoke tests remain
> pending maintainer/hardware steps. See [Architecture](docs/ARCHITECTURE.md),
> [Roadmap](docs/ROADMAP.md) and [Audit log](docs/AUDIT.md).
>
> **Reference hardware note:** on the development Katana 15 B12VGK (`MS-1585`), the
> installed `msi-ec` DKMS build (`r580.ecd3fbd`, module version 0.12) rejects the EC
> firmware (`Your firmware version is not supported!`; exact EC firmware string
> unconfirmed without raw EC access). Upstream `msi-ec` main (module version 0.19)
> matches the `1585EMS2.1` firmware family via truncated firmware matching (expected to
> cover the board if its EC firmware is `1585EMS2.1xx`), but that newer driver has not
> been installed or hardware-validated here.
> Basic telemetry works through the `msi_wmi_platform` hwmon device, but EC-based
> features (performance, battery limit, system toggles) remain unvalidated on this
> machine until the maintainer updates `msi-ec` via normal package channels and runs
> the hardware smoke checklist (see Roadmap M3.5 and `docs/RELEASE.md`). M4
> Performance/Battery modules are verified against fake sysfs fixtures and report
> `msi_ec_unsupported_firmware` honestly on this machine; a hardware smoke test on an
> `msi-ec`-supported board is still pending.

## Goal

Replace the fragmented set of MSI utilities on Linux (MControlCenter and model-specific
scripts; per-key RGB tools such as msi-perkeyrgb and MSIKLM only *eventually*, after
1.0) with **one** model-aware, safe and modular application:

- One hub for performance/fan modes, battery care, keyboard lighting, system toggles,
  monitoring and profiles.
- Unprivileged **CLI** and **PyQt6 GUI** clients talking to a single system daemon over
  D-Bus.
- **Kernel-first**: use `msi-ec` (in-tree subset or DKMS build), the `msi_wmi_platform`
  and other `hwmon` devices, `power_supply`, `leds` and HID interfaces. No arbitrary EC
  poking in normal operation.
- **Probe, don't assume**: capabilities are discovered at runtime from the kernel and
  HID, not hardcoded per laptop model. A small board-profile database only adds
  metadata, quirks and display names.
- **Honest verification**: modules that can read state back do so; the write-only RGB
  HID protocol reports its state as cached/unverified instead of pretending a read-back.
- The existing [`msi-katana-rgb`](https://github.com/sarpowsky/msi-katana-rgb) keyboard
  RGB controller is carried forward as the first **Lighting** module implementation,
  preserving all of its
  features (4-zone color picker, effects, save-to-flash) and adding profile
  integration.

## Current implementation (M1 + M2 + M3 + M4 + M5 + M6)

**M1 — read-only core:**
- Backends/probes for DMI identity (allowlisted fields only), `msi-ec` (loaded,
  installed, inferred unsupported firmware, attributes/readings), `ec_sys`
  write-support with modprobe precedence/source paths, `hwmon` (including
  `msi_wmi_platform`), `power_supply` (system-scope batteries only), `leds`, `hidraw`
  (none of serial/UUID/HID_UNIQ are ever read), tool/conflict detection and legacy
  `msi-katana-rgb` artifact detection.
- Board profile `MS-1585` plus `doctor` findings (severity, details, redacted `--dump`).
- Hardware-free tests use fake sysfs/proc/etc trees (`tests/msi_test_helpers.py`);
  `MSI_CENTER_SYSFS_ROOT` is supported for tests only.

**M2 — daemon, D-Bus, polkit, stores, CLI migration:**
- `msi-centered` daemon (`python -m msi_center.daemon`) with single-instance lock
  (`/run/msi-center/daemon.lock`), structured logging, graceful SIGTERM/SIGINT,
  `SIGHUP` rescan, udev monitor (pyudev) and logind `PrepareForSleep` resume rescan.
- Typed settings schema/validator, module contract/registry, `DaemonService`, JSON
  state store (`/var/lib/msi-center/state.json`), custom profile store
  (`/var/lib/msi-center/profiles/*.toml`, built-ins `balanced`/`quiet`/`max`), automation
  rules (`/var/lib/msi-center/automation.toml`), admin config
  (`/etc/msi-center/config.toml`).
- D-Bus API `org.msicenter.Daemon` (`/org/msicenter/Daemon`,
  `org.msicenter.Daemon1`): info/status/modules/schema/state/apply/doctor/rescan,
  profile CRUD/apply, auto-switch and boot-restore settings, and signals
  `ModuleStateChanged`, `DeviceChanged`, `ActiveProfileChanged`,
  `AutoSwitchTriggered`. Transport is `dbus-fast` raw messages with JSON payloads;
  signals subscribe via `AddMatch`.
- Polkit authorization (`org.msicenter.apply`, `org.msicenter.profiles`,
  `org.msicenter.experimental` for experimental settings) checked inside the daemon;
  callers/denials tested end-to-end on a private bus.
- `msi-center status [--json]` and `msi-center doctor [--json] [--dump]` are now
  unprivileged D-Bus clients of the daemon; without a reachable daemon they exit 1 with
  a `systemctl enable --now msi-centered` hint. `MSI_CENTER_BUS_ADDRESS` overrides the
  bus address for tests/custom buses.
- Packaging/contrib skeletons: `contrib/msi-centered.service` (`Type=dbus`, static
  hardening checks tested and `systemd-analyze verify` validated; a real root-level
  systemd end-to-end unit test for sysfs/hidraw access remains a pre-release item),
  D-Bus bus policy (scoped to `Daemon1` method calls), polkit actions, `uaccess`-only
  udev rule, example config.
- M2 hardening details: coalesced rescan coordinator, sender-verified D-Bus signals
  (owner tracking for daemon and logind), 64 KiB JSON payload cap with non-finite
  rejection, transactional state writes, interactive polkit timeout with cancellation,
  and experimental-setting gates on profiles and boot restore. Kernel-journal reading
  of `msi-ec` rejection messages is not wired yet; M2 infers
  `msi_ec_unsupported_firmware` from module state + `modules-load.d`.
- The M2 milestone itself shipped no production modules; the trivial module used in
  daemon tests remains test-only. The first production module (Lighting) arrives in M3.

**M3 — Lighting module (`msi-katana-rgb` migration), CLI, GUI:**
- `msi_center.modules.lighting`: pure protocol packet builders for the Katana 4-zone
  HID controller (`msi_4zone_v1`: select zones, steady/breathing/color cycle/wave/off,
  save/load flash, 64-byte reports with at most 13 color keyframes, golden-packet
  tests preserving the legacy time=100 last-keyframe behavior).
- `LightingModule` in the static registry: probes the expected HID controller from the
  board profile / snapshot (capability `lighting.keyboard_rgb_4zone`), exposes schema
  settings (`effect`, `colors`, `speed`, `direction`, `zone_mask`), merges partial
  patches, opens the HID device per apply via lazy hidapi (re-resolving on hotplug/
  resume), and reports write-only `write_ack` verification with cached state marked
  `known`/`unverified` (unknown until first apply).
- `msi-center lighting get|set|off|presets [--json]` CLI subcommands talking to the
  daemon, plus `msi-center migrate-katana-rgb [--yes]` (explicit root command that
  removes only allowlisted legacy `msi-katana-rgb` files/udev rule; doctor beforehand
  flags them).
- `msi-center-gui` PyQt6 desktop app: sidebar from daemon modules + Lighting page
  ported from the old app (4 zone color buttons, apply checkboxes, quick presets,
  effect/speed/direction controls, Apply Temporary / Apply & Save / Turn Off, state &
  status labels). D-Bus calls run on a background asyncio bridge thread; the page shows
  unavailable-module reasons, offers Retry/Cancel after Polkit denial, and refreshes on
  daemon `ModuleStateChanged`/`DeviceChanged` signals. GUI tests run headless with
  `QT_QPA_PLATFORM=offscreen`; `--version` works without PyQt6 installed and missing
  PyQt6 prints a clear install hint.
- Extras: `gui = ["PyQt6>=6.6"]`, `lighting = ["hidapi>=0.14"]`; dev installs include
  PyQt6 for headless GUI tests.
- Hardware smoke test on the physical Katana (and the root-level systemd unit test)
  still needs to be run on a real machine; packet/CLI/GUI behavior is covered by
  hardware-free tests.

**M4 — Performance, Battery, Dashboard/System:**
- `PerformanceModule`: probes msi-ec at runtime for `available_shift_modes` /
  `available_fan_modes` and `cooler_boost`; builds its schema enums from the runtime
  lists (nothing hardcoded), validates values against fresh runtime lists on apply,
  writes allowlisted attributes (`shift_mode`, `fan_mode`, `cooler_boost`) with
  `read_back` verification, reports mismatch/partial-failure errors, warns when
  Super Battery is active during a shift-mode change, and reports unavailable reasons
  (`msi_ec_unsupported_firmware`, `msi_ec_missing`, `msi_ec_not_loaded`,
  `msi_ec_no_device`, `msi_ec_attributes_missing`, `permission_denied`). Settings use
  the `daemon` persistence class.
- `BatteryModule`: single `charge_limit` setting backed by
  `charge_control_end_threshold` with 0..100 schema bounds and read-back verification;
  the start threshold is shown read-only as the msi-ec driver-derived `end - 10`;
  optional `super_battery` bool backed by msi-ec; battery summary includes capacity,
  status and health (`energy_full`/`energy_full_design` or charge fallback); warns when
  TLP or power-profiles-daemon is present; partial capability support (only charge
  limit or only Super Battery) and clear unavailable reasons.
- `SystemModule` ("Dashboard", read-only): exposes live temperatures and fans (hwmon
  incl. `msi_wmi_platform` RPM plus msi-ec `%` readings), battery summary, current
  shift/fan/cooler/Super Battery state, device/BIOS/kernel/board-profile/msi-ec firmware
  info and high/medium `doctor` health warnings. The daemon runs a `TelemetryPoller`
  (default 1 s interval) that refreshes only volatile telemetry off the event loop
  (no per-tick `modinfo`/`/proc`/udev/static scans), keeps a snapshot generation guard
  so stale polls cannot overwrite a newer rescan, caches the result, updates Dashboard
  state and emits throttled `ModuleStateChanged` signals only when telemetry actually
  changes; structural changes still emit `DeviceChanged`, while mutable setting values
  do not cause spurious `DeviceChanged` events. Apply/profile hardware I/O runs off the
  event loop and refreshes the cached snapshot/Dashboard state immediately.
- Generic schema-driven CLI: `msi-center module list|schema <m>|state <m>|set <m>
  KEY=VALUE ... [--save] [--json]` covers Performance and Battery (Dashboard/status via
  `msi-center status`); `status` now shows battery health. Apply errors are reported to
  stderr with a non-zero exit code, and an unavailable module reports its actual reason
  instead of an unknown-setting error.
- PyQt6 GUI: schema-driven settings pages for Performance and Battery and a read-only
  Dashboard page with Refresh, using the background bridge, unavailable-module
  disabling with reason, Polkit Retry/Cancel flow, cross-thread/deleted-widget guards
  and signal-driven refresh (`BridgeModuleController` generalizes the Lighting bridge
  controller). Settings pages submit only changed fields, surface read-back errors and
  warnings/battery info from `ApplyResult`/state instead of claiming success, rebuild
  their form when a module's runtime schema becomes available, and Dashboard treats
  `degraded` as refreshable and formats missing battery fields as `n/a`. Offscreen tests
  cover apply/error/retry/deferred/deleted/external update/schema rebuild and bridge
  round-trips, including degraded/inactive availability and secret redaction.
- `doctor` now reports `battery_charge_threshold_missing` on systems where EC battery
  limiting is unavailable and lists available shift/fan modes in `msi_ec_ready` details.
- Residual hardware items: M4 Performance/Battery require upstream `msi-ec` support for
  the reference Katana (M3.5) or another supported test board; fake-sysfs tests cover
  full/partial/unsupported/permission-denied scenarios, but no real EC writes have been
  smoke tested yet.

**M5 — Profiles and Automation:**
- **Profile store & API:** TOML profiles carry `schema_version = 1` (unknown versions
  rejected) with built-in read-only `balanced`/`quiet`/`max` placeholders (currently
  empty; applying them reports a "no applicable settings" warning and does not switch
  the active profile) plus custom files in `/var/lib/msi-center/profiles/`.
  `ListProfiles`/`GetProfile` include an `active` flag and `schema_version`.
  `SaveProfile` validates every module section against the runtime schema (including
  module semantic validators such as the Lighting steady colour/zone-count check) before
  Polkit; `ImportProfile` validates TOML (64 KiB cap, schema version, module schemas,
  experimental gate) and `ExportProfile` returns `schema_version` + canonical TOML.
  `ApplyProfile` applies modules in the fixed order
  `performance → battery → system_controls → lighting → fan_thermal` then alphabetical,
  skips unknown/unavailable/invalid stale modules with warnings, catches per-module
  apply exceptions so other modules still run, reports top-level errors/warnings/read-back
  results, and only updates `active_profile`/emits `ActiveProfileChanged` when at least
  one planned module succeeded. The **Lighting profile section** is wired through the
  same save/apply/export path (write-ack verification, flash-save option). Deleting a
  profile referenced by automation rules or boot restore config is refused; deleting the
  active profile clears `active_profile`.
- **Profile CLI:** `msi-center profile list|show|apply|save|import|export|delete`
  (plus `--json`/`--toml`/`--save`/`--force` options) runs through the daemon.
  `save`/`import` accept TOML or JSON files or stdin; `export` prints TOML or writes
  `--output FILE` (refusing to overwrite without `--force`); apply reports partial
  successes as "Applied with errors", empty/no-op profiles as "No settings applied",
  and apply errors go to stderr with a non-zero exit code. `profile list` marks the
  active profile.
- **Auto-switch & restore CLI:** `msi-center automation show|set` (AC/battery/PPD
  mapping, patch semantics, `--clear`) and `msi-center restore show|set|clear|status`
  wrap `Get/SetAutoSwitch`, `Get/Set/ClearBootRestore` and `GetRestoreStatus`; clearing
  API-set restore returns to the `/etc` fallback without the daemon writing `/etc`.
- **Auto-switch engine:** rules in `/var/lib/msi-center/automation.toml` support
  `on_ac`, `on_battery` and an optional `on_ppd_profile` mapping
  (`power-saver`/`balanced`/`performance` → profile). `SetAutoSwitch` validates every
  referenced profile against the current schema and requires
  `org.msicenter.experimental` when a referenced profile contains experimental settings.
  Power source comes from `power_supply` AC `online` attributes with a battery `status`
  fallback; power-profiles-daemon is watched via owner-verified D-Bus
  `PropertiesChanged` signals (`PowerProfilesWatcher`), including late start, owner
  loss (reports `None` to clear the PPD rule match) and re-reading `ActiveProfile` on a
  new owner. udev/power_supply rescans and telemetry polls run a post-snapshot hook that
  evaluates rules; a matching `on_ppd_profile` rule takes precedence over AC/battery
  rules. Automatic applies use already-authorized stored profiles (no interactive
  Polkit prompt), emit `AutoSwitchTriggered(rule, profile)` and persist the active
  profile. Restore/evaluate/apply work is serialized through one async operation lock;
  an all-skipped auto-switch apply is not considered done, does not switch the active
  profile and retries later. A manual `ApplyProfile` overrides the current trigger's
  rule until the trigger changes by default (configurable via
  `[automation] manual_override = false` in `/etc/msi-center/config.toml`). Unchanged
  triggers that already applied are skipped; failed applies retry on a later
  post-snapshot pass. **Auto-switch rules win over boot/resume restore** when both are
  configured.
- **Boot/resume restore:** `SetBootRestore` config (profile + explicit modules) lives in
  `/var/lib/msi-center/state.json` and overrides the admin-owned `/etc` fallback profile
  without the daemon ever writing `/etc`. `SetBootRestore` validates referenced profile
  sections and requires `org.msicenter.experimental` for experimental settings in
  either the profile or explicit modules. Boot restore precedence is last-applied
  `daemon` settings (lowest) < restore profile sections < explicit
  `boot_restore.modules` (highest); it applies each module's `on_boot_restore` in fixed
  order, then evaluates auto-switch rules (so the active rule wins). The daemon starts
  serving the bus immediately and runs boot restore as a background task with a bounded
  15 s device wait; unavailable modules/settings leave restore status `degraded`
  (visible via `GetRestoreStatus`, including attempts/retries) and are retried on
  `DeviceChanged` post-snapshot passes — only the pending modules, capped at 5 retries,
  and an explicit user Apply/ApplyProfile for a module clears it from the pending list.
  Missing restore profiles are warnings rather than crashes. On logind
  `PrepareForSleep` resume the daemon re-probes devices off the event loop (including
  changed `/dev/hidrawN` nodes), reopens HID transports on the next Lighting apply and
  re-applies restore state with last-applied persisted daemon settings taking
  precedence over the boot profile, then re-evaluates auto-switch rules.
- **GUI Profiles & Automation page:** lists built-in/custom profiles with active marker
  and details, Apply/Delete, TOML Export/Import dialogs (import size checked),
  auto-switch selectors (AC/battery/PPD mapping), boot restore profile selector
  (preserving stored explicit modules) plus Clear API-set restore and restore status
  text. All operations run through the background bridge (`BridgeProfilesController`),
  report errors/warnings in the status label (including "No settings applied"),
  coalesce refresh requests received while busy after the operation finishes, and
  refresh on `ActiveProfileChanged`/`AutoSwitchTriggered`/`DeviceChanged` signals.
  `MainWindow`/`msi-center-gui` include this page.
- New backends/events: `read_ac_online()` in `power_supply`, robust
  `PowerProfilesWatcher`, `ClearBootRestore` and `GetRestoreStatus` D-Bus methods and
  client methods, post-snapshot hooks in `RescanCoordinator`/`TelemetryPoller`, and
  background-thread snapshot application for restore/rescan paths.
- Residual hardware items are unchanged: M4 Performance/Battery real EC writes require
  upstream `msi-ec` support for the reference Katana (`M3.5`) or another supported test
  board; physical Katana Lighting HID/flash smoke test and the root-level systemd unit
  end-to-end test remain pending. M5 is verified against fake sysfs trees, injected HID
  transports and a private D-Bus bus.

**M6 — Advanced controls (experimental fan curves, system controls, board profiles):**
- **`system_controls` module:** probes `msi-ec` for webcam, webcam block, Fn/Win key
  side and USB power share attributes, plus a keyboard backlight LED
  (`*::kbd_backlight`, preferring `msiacpi::kbd_backlight`), exposing only the
  capabilities actually present as a dynamic schema (bools/enums/int brightness
  0..max). Writes go through the expanded `MsiEcBackend` allowlist and validated
  `write_led_brightness` helper with read-back verification, mismatch/partial errors,
  daemon persistence, profile/boot-restore support and clear unavailable reasons
  (`permission_denied`, `msi_ec_*`). On partial systems (e.g. the reference Katana
  where msi-ec is unsupported but the LED exists) only the backlight is exposed with an
  explicit warning.
- **`fan_thermal` experimental module (ec_sys, board-profiled only):** off by default;
  available only when `/etc/msi-center/config.toml` sets `[experimental] fan_curves =
  true`, the board profile contains a hardware-verified `[fan_curve]` register map
  (`verified = true`, mode/curve register offsets/values, point limit and temperature
  bounds all validated), `ec_sys` is loaded with `write_support=1`, and the bounded
  EC io file is readable. All binary I/O goes through a new allowlisted
  `EcSysFanCurveBackend` (offsets 0..255, no file creation, no arbitrary strings,
  <=256-byte space), writing the padded monotonic curve bytes first and the manual
  mode byte last **after switching to auto first, verifying the curve bytes, and
  verifying the manual byte**; any write error or read-back mismatch reverts to auto
  again (reported in warnings/errors) and never leaves a half-written curve active in
  manual mode. Schema adds a `curve` kind (2..max points `[temperature_c, fan_percent]`,
  strictly increasing temperatures, non-decreasing fans, profile bounds, 0..100 fan
  range and profile `min_top_fan` minimum at the hot end) and marks `mode`/`curve`
  `risk="experimental"`, `persist="session_only"`. Applying custom curves requires
  `org.msicenter.experimental` (`auth_admin_keep`); the safe revert patch
  `{"mode": "auto"}` only requires `org.msicenter.apply`. State decodes mode/curve from
  the EC (`curve_known`, unknown mode reported as `null`, no cached values labelled
  read-back), read-back mismatches/errors are explicit, and state/GUI include a
  prominent risk notice. The module retains a safe-revert handle across failed re-probes
  (reverting on a probe that drops the module when possible and retrying at shutdown
  even if reads fail); `on_shutdown`/`Service.shutdown`/daemon shutdown best-effort
  revert the mode register to auto. `on_boot_restore`/profiles work through the same
  experimental gates.
- **No untested EC offsets are shipped:** the reference `MS-1585` board profile has no
  `[fan_curve]` section, so even with `fan_curves = true` the module honestly reports
  `fan_curve_profile_missing` (plus distinct reasons for disabled config, missing
  profile, firmware mismatch, invalid profile, `ec_sys` not loaded/write support off,
  missing io or permission denied). Fan-curve profiles are matched only by exact
  `board_name` (product-name fallback strips `fan_curve`) and must list allowed
  `bios_versions` and/or `ec_fw_versions`, which are checked at probe. Adding a board
  curve requires a hardware-verified profile and fixture; tests use a synthetic verified
  profile/fake EC io file. `doctor` continues to flag `ec_sys write_support=1` as high
  severity regardless of this opt-in.
- **CLI/GUI:** generic `module` CLI supports the new `curve` assignment format
  (`TEMP:FAN, TEMP:FAN, ...`), lists/exposes `system_controls` and `fan_thermal`; the
  schema-driven PyQt6 settings page supports curve line editing with validation and
  displays a highlighted experimental risk notice from module state.
- **Board profiles:** the implementation/contribution workflow and safety/reset guide
  are documented below; existing `MS-1585` metadata/fixture tests remain valid and any
  shipped profile must have a fixture or captured `doctor --dump` report.

### Experimental fan curves — safety and reset

`fan_thermal` is disabled by default. Only an administrator editing
`/etc/msi-center/config.toml` can set `[experimental] fan_curves = true`, and the daemon
will still refuse to expose it unless the board has an exact-match, hardware-verified
`[fan_curve]` profile whose `bios_versions`/`ec_fw_versions` match the running system
and `ec_sys` write support is already available. Applying a custom curve still requires
interactive admin authorization for `org.msicenter.experimental` (`auth_admin_keep` in
the shipped Polkit policy); reverting to `mode = auto` only needs the normal apply
action. Wrong EC values can overheat or damage hardware: never guess offsets or copy
another board's curve. To reset, apply `mode = auto` (`msi-center module set fan_thermal
mode=auto`), set `fan_curves = false` and **restart** the daemon (SIGHUP only rescans;
config is read at startup), and remove `fan_thermal` from any boot restore config or
auto-switch-referenced profile because those automatic paths can re-apply session-only
settings on boot/trigger. The daemon also attempts to restore auto mode on clean
shutdown and after failed/mismatched writes. A crash or forced kill can leave the last
written EC state active until the EC/firmware is reset — do a full power-off/EC reset
(warm reboot may not reset EC RAM) and only enable fan curves with a tested board
profile and appropriate thermal supervision.

### Board profiles and contribution workflow

Board profiles in `src/msi_center/data/boards/<board>.toml` are metadata only:
capabilities still come from runtime probing. To contribute a board, open an issue with
the redacted `msi-center doctor --dump --json` report (never include serials/UUIDs or
`HID_UNIQ`), describe the tested features/model/BIOS/EC kernel version, and add a
profile + test fixture (or captured report) for that board. `[lighting.kb_rgb]` holds
known RGB controller VID/PID metadata; optional `[fan_curve]` must include
`verified = true`, exact-board-only matching, `bios_versions` and/or `ec_fw_versions`
allowlists, validated mode/curve register offsets (2..8 points, non-overlapping mode
register, values 0..255), mode values, temperature bounds and `min_top_fan` — unverified
or malformed sections are rejected by the loader. The current fan-curve layout is a
fixed interleaved byte sequence of `[temperature_c, fan_percent]` pairs padded with the
last point and assumes the EC uses 0..100 fan-percent units; verify this against real
hardware before contributing, and extend the profile model (e.g. separate CPU/GPU
temperature/fan arrays or N+1 speed tables) if a target board differs. Additional RGB
controllers are added only when a maintainer can test the hardware.

### Development

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/python -m pytest
.venv/bin/ruff check src tests
.venv/bin/mypy
.venv/bin/msi-center --version
.venv/bin/msi-center lighting presets
.venv/bin/msi-center module list
.venv/bin/msi-center module schema system_controls
.venv/bin/msi-center profile list
.venv/bin/msi-center automation show
.venv/bin/msi-center restore status
QT_QPA_PLATFORM=offscreen .venv/bin/msi-center-gui --version
# packaging validation
bash -n packaging/arch/PKGBUILD packaging/arch/msi-center.install
desktop-file-validate contrib/msi-center.desktop
(cd packaging/arch && makepkg --printsrcinfo | diff -u .SRCINFO -)
# reproducible release source tarball (excludes AUR packaging; upload as release asset)
scripts/build-release-tarball.sh 1.0.0 v1.0.0 dist/msi-center-1.0.0.tar.gz
```

Tests spawn a private `dbus-daemon` and a real daemon subprocess (or an in-process
daemon thread for Lighting tests) for CLI/protocol/GUI tests; no root, system bus or
MSI hardware is required.

Development follows test-driven development: failing tests first, then the smallest
implementation to pass, then refactor with lint/type checks green.

## Supported modules

| Module | What it does | Primary backends | Phase |
|---|---|---|---|
| **System / Dashboard** | Device identity (model, board, BIOS, EC firmware), temps, fans, battery, daemon/module health, `doctor` diagnostics | DMI, `hwmon` (incl. `msi_wmi_platform`), `msi-ec`, `power_supply`, `/proc` | M1 `status` + M4 read-only Dashboard module/UI |
| **Performance** | Shift mode (`eco` / `comfort` / `sport` / `turbo` as available), fan mode, Cooler Boost | `msi-ec` sysfs | M4 (fake sysfs verified; hardware gated by M3.5) |
| **Battery** | Charge limit (single end threshold; derived start shown read-only), Super Battery, battery health/status | `power_supply`, `msi-ec` | M4 (fake sysfs verified; hardware gated by M3.5) |
| **Lighting** | Keyboard RGB zones/effects (existing `msi-katana-rgb`), save-to-flash; future RGB controllers plug in behind the same module contract | HID (`hidraw`) | M3 |
| **Fan & Thermal** | Temperature/fan monitoring; opt-in, per-board validated fan curves (experimental, `ec_sys`; off by default, Polkit admin gate, auto-first write/revert, shutdown auto revert) | `hwmon`, `msi-ec`, `ec_sys` | M6 (fake sysfs/verified-profile tests; no untested board offsets shipped; hardware smoke pending) |
| **Keyboard & System controls** | EC-exposed toggles such as webcam on/off/block, Fn/Win swap, USB power share, keyboard backlight brightness where present | `msi-ec` sysfs, `leds` | M6 (fake sysfs verified; unavailable on reference MS-1585 until M3.5; hardware smoke pending) |
| **Profiles & Automation** | Named profiles spanning all modules, auto-switch on AC/battery or power-profile changes, boot/resume restore, import/export | Core profile + automation engine | M5 (fake sysfs/private-bus verified; GUI page) |
| *GPU & Display (deferred)* | GPU status and external-tool hints — post-1.0, not promised in 1.x | `hwmon`, `/proc` | post-1.0 |

EC-based rows are gated on an installed `msi-ec` driver that accepts the test machine's
firmware (upstream main 0.19 supports the `1585EMS2.1` family; the reference machine
still runs the older rejecting DKMS build, see Roadmap M3.5). Cross-cutting pieces: **daemon** (`msi-centered`, single intended
hardware writer), **CLI** (`msi-center`), **GUI** (PyQt6 desktop app with module pages),
packaging for Arch / AUR, udev rules (`uaccess` only), D-Bus + polkit policies, systemd
unit. A tray client is deferred post-1.0.

## High-level architecture

```mermaid
flowchart TB
    subgraph Clients["Clients (unprivileged)"]
        GUI["GUI - PyQt6<br/>app shell + module pages"]
        CLI["CLI - msi-center<br/>status · doctor · module · profile"]
    end

    BUS(("D-Bus system bus<br/>org.msicenter.Daemon"))

    subgraph Daemon["msi-centered (root systemd service, single intended hardware writer)"]
        API["D-Bus API + polkit checks"]
        CORE["Core<br/>device probe · capabilities · schema validation · profiles · automation · events · config"]
        subgraph Modules["Modules (static registry)"]
            M1["system"]
            M2["lighting<br/>(msi-katana-rgb)"]
            M3["performance"]
            M4["battery"]
            M5["fan / thermal"]
            M6["system controls"]
        end
        API --> CORE
        CORE --> M1 & M2 & M3 & M4 & M5 & M6
    end

    subgraph Backends["Backends (kernel / OS interfaces)"]
        SYSFS["msi-ec sysfs<br/>/sys/devices/platform/msi-ec"]
        HWMON["hwmon (incl. msi_wmi_platform)<br/>power_supply · leds"]
        HID["HID / hidraw<br/>(keyboard RGB, 1462:1601)"]
        DMI["DMI identity<br/>/sys/class/dmi/id (no serials)"]
        ECSYS["ec_sys (opt-in experimental)"]
        PROC["/proc · /sys · udev/logind"]
    end

    GUI --> BUS
    CLI --> BUS
    BUS --> API
    M1 --> DMI & HWMON & PROC
    M2 --> HID
    M3 --> SYSFS
    M4 --> SYSFS & HWMON
    M5 --> SYSFS & HWMON & ECSYS
    M6 --> SYSFS & HWMON
    Backends --- HW[(MSI laptop hardware / EC)]
```

Key rules:

- Only the daemon writes hardware state. GUI and CLI are thin D-Bus clients; competing
  outside writers are detected per resource by `doctor` (single writer is best effort).
- Modules are registered statically, declare their backend requirements, probe
  capabilities, and expose a typed settings schema used for validation and GUI hints.
- Every apply reports its verification level (`read_back`, `write_ack`, or `none`);
  success is never assumed from a write alone when read-back is supported. The
  write-only RGB protocol uses cached state marked unverified.

## Planned repository layout

```text
msi-center/
├── pyproject.toml
├── README.md
├── LICENSE
├── docs/
│   ├── ARCHITECTURE.md
│   ├── ROADMAP.md
│   └── AUDIT.md
├── src/msi_center/
│   ├── core/            # device identity, capabilities, registry, schema, config, profiles, automation, events
│   ├── backends/        # dmi, sysfs, msi_ec, hwmon, power_supply, leds, hidraw, ec_sys, proc
│   ├── modules/
│   │   ├── system/
│   │   ├── lighting/    # migrated msi-katana-rgb (protocol driver + module + GUI page)
│   │   ├── performance/
│   │   ├── battery/
│   │   ├── fan_thermal/
│   │   └── system_controls/
│   ├── daemon/          # msi-centered service + D-Bus API + polkit authorization
│   ├── clients/         # dbus client, hand-written CLI, PyQt6 GUI shell/pages
│   └── data/            # board profiles, built-in profiles, schemas
├── contrib/             # systemd unit, D-Bus policy, polkit action, udev rule, desktop entry, icons
├── packaging/arch/      # PKGBUILD
└── tests/               # unit tests, fake sysfs fixtures, HID mock, CI
```

## Documentation

- [User guide](docs/USER_GUIDE.md) — installation, `msi-ec` setup, CLI/GUI usage,
  feature matrix, troubleshooting (`doctor`), tool conflicts, migration, experimental
  fan-curve reset guidance and board-profile contribution.
- [Release guide](docs/RELEASE.md) — SemVer/API versioning, release checklist and known
  residual items.
- [Changelog](CHANGELOG.md) — 1.0.0 feature summary and known limitations.
- [Migration notice](docs/MSI_KATANA_RGB_MIGRATION.md) — `msi-katana-rgb` migration.
- [Architecture](docs/ARCHITECTURE.md) — principles, layers, module contract, daemon and
  D-Bus design, config/persistence, security, packaging, testing, ADRs.
- [Roadmap](docs/ROADMAP.md) — milestones, module scope, acceptance criteria, risks.
- [Audit log](docs/AUDIT.md) — logical audit findings and resolutions (Claude Opus 5.5
  and Antigravity Gemini 4 Neon audits).
