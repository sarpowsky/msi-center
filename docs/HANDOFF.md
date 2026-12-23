# Handoff — msi-center (1.1.0 released locally, remaining: push/AUR + hardware smoke tests)

## Where we are

- **Repository:** local git repository on `main` (baseline import commit `b99c765` plus
  release-execution commits), with **annotated local tags `v1.0.1`** and **`v1.1.0`**,
  and **no remote configured / no push** (`gh` is not authenticated). Remote publication
  is still pending.
- **Completed milestones:** M1 (read-only core), M2 (daemon/D-Bus/polkit/stores),
  M3 (Lighting module migration from sibling `../msi-katana-rgb`,
  lighting CLI + PyQt6 GUI), M4 (Performance, Battery, Dashboard/System modules,
  telemetry polling, schema-driven module CLI + PyQt6 pages, doctor/status battery
  updates), M5 (Profiles & Automation: schema-versioned profiles/TOML import-export,
  profile/automation/restore CLI/GUI, Lighting profile section, auto-switch/PPD/manual
  override, bounded boot/resume restore with pending-only capped retries, active profile
  API), M6 (experimental board-profiled `ec_sys` fan curves behind admin config + Polkit,
  `system_controls` msi-ec toggles/LED backlight, `curve` schema/CLI/GUI + risk notice,
  board-profile fan_curve validation/firmware/exact-board matching and contribution/reset
  guide). Audits 1–8 in AUDIT.md; all findings fixed test-first.
- **M7 prepared + local release execution:** app/package version `1.0.1` (daemon API
  `v1`), production `packaging/arch/PKGBUILD` + `.SRCINFO` + `msi-center.install`,
  desktop entry/icon, `docs/USER_GUIDE.md`, `docs/RELEASE.md`, `CHANGELOG.md`,
  `docs/MSI_KATANA_RGB_MIGRATION.md`, GitHub issue templates and Arch container CI job.
  Release execution adds `scripts/build-release-tarball.sh` (deterministic `git
  archive` based tarball excluding `packaging/`), `PKGBUILD` source switched to the
  GitHub release asset URL `.../releases/download/v1.0.1/msi-center-1.0.1.tar.gz` with
  its real sha256 pinned, `.SRCINFO` synced, local annotated `v1.0.1` tag, local tarball
  at `dist/msi-center-1.0.1.tar.gz` (gitignored) plus sidecar checksum, and release
  tarball/packaging tests updated. The release asset is not uploaded yet (URL not live
  until maintainer uploads the exact local tarball).
- **Released as 1.1.0:** the redesigned desktop app on `main` (fast-forwarded from
  `gui-redesign`): cooler drawing on the Dashboard, marked temperature history, instant
  controls, saved profiles and the Reduce motion choice. It is unchanged in daemon API v1
  and was tested with fake data and on a private bus, not against real hardware.
- **Current verification:** `518 passed` in the repository checkout via
  `.venv/bin/python -m pytest`; `.venv/bin/ruff check src tests` clean; `.venv/bin/mypy`
  clean (65 source files); `bash -n`, `desktop-file-validate`, `systemd-analyze verify`
  (with patched ExecStart), `makepkg --printsrcinfo` diff clean; release tarball builds
  byte-identically across umasks (`022`/`002`/`077`), matches the pinned `PKGBUILD`
  sha256 from `v1.0.1`, and extracted tarball pytest passes with packaging/git tests
  skipped; `namcap` absent locally.
- **Current docs:** [README.md](../README.md), [USER_GUIDE.md](USER_GUIDE.md),
  [RELEASE.md](RELEASE.md), [CHANGELOG.md](../CHANGELOG.md),
  [MSI_KATANA_RGB_MIGRATION.md](MSI_KATANA_RGB_MIGRATION.md),
  [ARCHITECTURE.md](ARCHITECTURE.md), [ROADMAP.md](ROADMAP.md),
  [AUDIT.md](AUDIT.md) — keep them updated as work proceeds.
- **Remaining work:** steps that need external/maintainer access or real hardware:
  upload the exact `dist/msi-center-1.1.0.tar.gz` as the GitHub release asset and
  publish release notes from `CHANGELOG.md`; configure a remote and push `main` +
  annotated tag `v1.1.0`; observe GitHub Actions (including Arch packaging/namcap) green;
  push `PKGBUILD`/`.SRCINFO`/`.install` to AUR; publish the old-repo migration notice;
  clean Arch/CachyOS machine `makepkg -si`/pacman install, upgrade, uninstall test;
  root systemd unit end-to-end test. M3.5 is resolved: the reference
  machine runs `msi-ec` 0.19 and `doctor` reports `msi_ec_ready`; the hardware write
  smoke tests in RELEASE.md are next. Do not claim unsupported/unvalidated
  features work on hardware.
- **Residual hardware items:** M4/M5/M6 real EC/auto-switch/fan-curve smoke tests on an
  `msi-ec`-supported board after a normal driver update, Lighting physical HID
  write/flash test, root-level systemd unit end-to-end test (also verify hardened-unit
  debugfs `/sys/kernel/debug/ec/ec0/io` access and hardware behavior of fan-curve
  layout/percent units; no fan-curve offsets ship for MS-1585). `system_controls`
  reads correctly on the reference MS-1585 with `msi-ec` 0.19; writes are untested.

## Working agreement (non-negotiable)

1. **TDD is a core principle.** Write failing tests first (“red”), then the smallest
   implementation to pass (“green”), then refactor. Run:
   - `.venv/bin/python -m pytest`
   - `.venv/bin/ruff check src tests`
   - `.venv/bin/mypy`
   Never add production code without tests. Regression tests for every bug.
2. **Communication:** user speaks Turkish; give concise Turkish summaries at the end of
   turns. Code, comments, docs, identifiers and commit-style messages are in English.
3. **Audit every milestone logically.** Preferred: Claude Opus 5.5 via T3
   `delegate_task` with target `providerInstanceId="claudeAgent"`,
   `model="claude-opus-5-5"`, `options={"effort": "high"}`. Claude was rate-limited
   earlier; the user explicitly approved using a good Antigravity model instead:
   `providerInstanceId="antigravity"`, `model="gemini-4-neon"`,
   `options={"thought_level":"high"}`. Do not silently switch to another model.
   - Call `orchestrator_capabilities` once per thread before the first `delegate_task`.
   - Audit prompt must be read-only (no file edits), run `pytest`/`ruff`/`mypy`, and
     return prioritized findings (severity, location, issue, fix) + verdict.
   - `delegate_task` wait times out at 45s. If it times out, end the turn briefly with
     the audit thread link; completion wakes the thread — then apply findings test-first.
   - Record findings and resolutions in `docs/AUDIT.md` (keep the audit history).
4. **Honest reporting:** distinguish fake-sysfs/private-bus tests from real hardware.
   Residual hardware items so far: physical Katana smoke test for Lighting HID writes /
   flash save, real root-level `systemd` unit test for sysfs + `/dev/hidraw*` + debugfs,
   and real EC/auto-switch/fan-curve smoke tests once M3.5 enables `msi-ec` on the
   reference board (or an alternate supported board). `systemd-analyze verify` and
   static unit tests do pass.
5. **Safety/privilege rules:**
   - Never read/export DMI serial/UUID or `HID_UNIQ` (allowlisted fields only).
   - All mutating D-Bus methods validate schema before Polkit; normal writes use
     `org.msicenter.apply` / `org.msicenter.profiles`, settings with
     `risk="experimental"` additionally require `org.msicenter.experimental` —
     including referenced profiles in `SetAutoSwitch`/`SetBootRestore` and TOML imports.
     `fan_thermal` safe `{"mode":"auto"}` patch uses normal apply via module
     `requires_experimental` hook.
   - No raw EC poking/debug EC interfaces beyond the controlled, board-profiled,
     config+Polkit-gated `EcSysFanCurveBackend`; no fake/test backdoors in `src/`; tests
     use `MSI_CENTER_SYSFS_ROOT` fake trees and `MSI_CENTER_BUS_ADDRESS` private bus.
   - Never ship untested `[fan_curve]` offsets; reference `MS-1585` has none. Board
     profile requires `verified = true`, exact board match (product fallback strips
     `fan_curve`) and `bios_versions`/`ec_fw_versions` allowlist. Never force similar
     MSI EC configs.
   - Experimental fan curves off by default (`[experimental] fan_curves = false`), admin
     config + Polkit `auth_admin_keep`, monotonic/range/`min_top_fan` validation before
     any write, auto-first/verify/manual-last write order with failure revert, retained
     revert handle across failed re-probes and best-effort auto revert on clean shutdown.
   - Never touch real hardware in tests (inject fake HID transports; builtin
     `LightingModule` only opens hardware on `apply`; use fake EC io files).
   - Migration/deletion only allowlisted legacy paths; root-only CLI command.
   - Daemon never writes `/etc`; admin config `/etc/msi-center/config.toml` is read-only
     (log level, fallback boot profile, `[automation] manual_override`,
     `[experimental] fan_curves`).
6. **Keep docs truthful:** update README status/test count, ARCHITECTURE status/ADRs and
   AUDIT after each milestone/audit; keep HANDOFF current. Reset guidance must say
   daemon **restart** (not reload/SIGHUP), remove `fan_thermal` from boot restore and
   auto-switch profiles when resetting (session-only settings there can re-apply), and
   use full power-off/EC reset (warm reboot may not clear EC RAM).

## Environment

- CachyOS/Arch-based, Python 3.12.1 (pyenv). Project venv: `.venv` with `pytest`,
  `ruff`, `mypy`, `dbus-fast`, `pyudev`, `PyQt6` installed; editable install done with
  `.venv/bin/pip install -e '.[dev]'` (scripts: `msi-center`, `msi-centered`,
  `msi-center-gui`).
- `hidapi` (`hid`) is an optional runtime dependency (`[lighting]`), not required by
  tests (tests inject fake transports; default transport imports `hid` lazily).
- Private D-Bus tests spawn `dbus-daemon --session --address=unix:path=...` and set
  `MSI_CENTER_BUS_ADDRESS`; CLI subprocess tests start `python -m msi_center.daemon`.
- GUI tests run headless with `QT_QPA_PLATFORM=offscreen`.
- Reference machine facts (do not hardcode as universal):
  - MSI Katana 15 B12VGK, DMI board `MS-1585`, CachyOS, kernel `7.0.9-1-cachyos`;
    DMI BIOS read during 2026-12-21 release prep is `E1585IMS.311` (earlier handoff
    recorded `E1585IMS.10A`; treat exact BIOS/EC string as needing recheck after a
    normal package update — raw EC access was intentionally not used).
  - Since 2026-12-23: `msi-ec-dkms-git r758.92102fc` (0.19), EC firmware
    `1585EMS2.111`, `doctor` reports `msi_ec_ready`. The earlier r580 (0.12) build
    rejected this firmware.
  - Upstream `MControlSuite/msi-ec` main (2026-12-21 observation): commit `92102fc1`
    (2026-12-15), `MODULE_VERSION("0.19")`, truncates EC version to 10 chars and
    allows `1585EMS2.1` family (`1585EMS2.1xx`); PR #759 merged for Katana 15 B12VEK
    `1585EMS2.111`, hwmon fan RPM added, open issue #922 reports B12VGK
    `1585EMS2.111` rejected by an older driver. Upstream support exists in source but
    was **not installed, modprobed/reloaded or hardware-validated** here; no DKMS/EC
    changes were made. Safe verification steps are in `docs/RELEASE.md`.
  - `msi_wmi_platform` hwmon works (`fan1_input`/`fan2_input`), coretemp/NVMe etc.
  - `isw` loads `ec_sys` with `write_support=1`; legacy
    `/etc/udev/rules.d/99-msi-katana-rgb.rules` grants `MODE="0666"`; hidraw
    `1462:1601`; `mcontrolcenter`, `openrgb`, `msi-perkeyrgb` installed
    (`msi-perkeyrgb` targets SteelSeries, not this device); `power-profiles-daemon`
    present. Live `/sys/class/leds` has no `*::kbd_backlight` (keyboard is the 4-zone
    HID RGB device; `msiacpi::kbd_backlight` is registered by msi-ec, which is rejected).
- Older project (protocol reference): sibling `../msi-katana-rgb` repository
  (`src/keyboard.py`, `src/gui.py`).

## Codebase map

- `src/msi_center/backends/`: `host.py` (`HostSystem` root override, rejects `..`,
  existing-file `write_text` without `O_CREAT`), `dmi.py`, `modules.py`, `msi_ec.py`
  (allowlisted `MsiEcBackend`, telemetry probe; M6 writable allowlist adds webcam,
  webcam_block, fn_key, win_key, usb_power_share; bool set adds usb_power_share,
  printable/whitespace checks), `ec_sys.py` (probe + code-point-free bounded
  `EcSysFanCurveBackend` at `/sys/kernel/debug/ec/ec0/io`, offsets 0..255, <=256 bytes,
  no file creation, short-write loop), `hwmon.py`, `power_supply.py` (battery health,
  derived start `end-10`, allowlisted charge limit write, `read_ac_online()` AC adapter
  `online` with battery `status` fallback), `leds.py` (`read_leds`,
  `read_led_brightness`/`write_led_brightness` with validated LED names/bounds),
  `hidraw.py`, `tools.py`, `legacy.py`.
- `src/msi_center/core/`: `schema.py` (`SettingSpec`, `SettingsSchema`; kinds bool, enum,
  int, range, color, color_list, list, duration, curve; curve validates 2..max points
  `[temp_c, fan_%]` ints, profile temp bounds, 0..100 fan, strictly increasing temps,
  non-decreasing fans; bounds min/max_value, min/max_items; risk/persist fields),
  `modules.py` (`Module` Protocol, registry, `ApplyOptions`, `ApplyResult`,
  `ModuleStatus`, `DeviceContext(snapshot, host, config)`), `service.py`
  (`DaemonService`: serialized `RLock` + per-event-loop async operation lock; off-loop
  apply/apply_profile/restore/evaluate/shutdown; profiles schema/import-export/active
  flag; semantic validator + optional `requires_experimental` hook; referenced-profile
  validation/experimental gates; fixed apply order; partial failures; Lighting profile
  section; auto-switch rules/PPD/manual override/power triggers; boot/resume restore
  planning/precedence, bounded wait, pending-only capped retries, `ClearBootRestore`,
  `GetRestoreStatus`; delete reference checks; module `on_shutdown` via `shutdown()`;
  telemetry polling/refresh), `config.py` (`/etc/msi-center/config.toml` read-only admin
  defaults: `[daemon] log_level`, `[boot] fallback_profile`, `[automation]
  manual_override`, `[experimental] fan_curves` default false, rejects unknown
  keys/sections), `stores.py` (transactional `StateStore`, schema-versioned `ProfileStore`
  + canonical TOML dump/parse + built-in empty placeholders `balanced`/`quiet`/`max`,
  `AutomationStore` flat + nested `on_ppd_profile`, `fullmatch` validation), `models.py`
  (`FanCurveProfile` fields mode/auto/manual/curve register, max_points 2..8,
  temp_min/temp_max, min_top_fan default 70, bios_versions/ec_fw_versions; `BoardProfile`
  optional `fan_curve`), `profiles.py` (board profile parse/validation including
  `[fan_curve]` `verified = true` + register/overlap/points/bounds/version allowlist;
  product-name fallback strips `fan_curve` so EC offsets require exact `board_name`),
  `snapshot.py` (`DeviceSnapshot` incl. `ac_online`; structural `snapshot_changed`
  ignores volatile temps/fans/battery % and mutable setting values while keeping
  presence + `available_*_modes`; lightweight `collect_telemetry`), `doctor.py`,
  `migration.py`, `errors.py`.
- `src/msi_center/daemon/`: `main.py` (single-instance lock, signals, coordinator,
  udev/logind/`PowerProfilesWatcher` watchers, telemetry poller, background boot/resume
  restore with `evaluate=True` and 15 s bounded wait, task cancellation on shutdown,
  `service.shutdown()` in finally for module shutdown hooks), `server.py` (raw
  `dbus-fast` `Message` RPC with JSON-string payloads, 64 KiB cap/non-finite rejection/
  `allow_nan=False`, methods incl. `ImportProfile`, `ExportProfile`, `ClearBootRestore`,
  `GetRestoreStatus`, signals `ModuleStateChanged`, `DeviceChanged`,
  `ActiveProfileChanged`, `AutoSwitchTriggered`), `polkit.py`, `rescan.py`
  (coalesced/tracked coordinator, snapshot collect+apply off event loop, post-snapshot
  hook on change), `telemetry.py` (periodic telemetry off loop + post-snapshot hook on
  structural change), `events.py` (`UdevWatcher`, owner-verified `LogindWatcher`,
  owner-verified `PowerProfilesWatcher` with late-start/owner-loss/new-owner refresh),
  `lock.py`, `constants.py`.
- `src/msi_center/modules/`: `__init__.py` static `builtin_modules()` returns
  `LightingModule()`, `PerformanceModule()`, `BatteryModule()`, `SystemControlsModule()`,
  `FanThermalModule()`, `SystemModule()`; `lighting/` (`protocol.py`, `driver.py` lazy
  hidapi + handshake `get_feature_report`, `module.py` schema bounds
  `persist="hardware_flash"`, probe checks hidapi/node, `validate_settings` steady
  colour/zone semantic check, write-only cached state resets on partial failure/
  unavailability, `export_profile`/`on_profile`/`on_boot_restore`, per-apply transport
  reopen, save flash; `ui.py`); `performance/module.py` (runtime mode enums, capability
  probing, read-back verification, partial errors, Super Battery warning, daemon
  persistence, unavailable reasons); `battery/module.py` (`charge_limit` 0..100, derived
  start `end-10`, `super_battery`, health, TLP/PPD warnings, update_snapshot, partial
  capabilities/permission_denied); `system_controls/module.py` (dynamic msi-ec
  toggles/enums + `*::kbd_backlight` LED int brightness, read-back/partial errors,
  daemon persist, profile/restore, `validate_settings` rejects equal fn/win pair,
  partial LED-only warning, unavailable reasons); `fan_thermal/module.py` (requires
  `DaemonConfig.fan_curves_enabled`, exact verified profile, matching firmware
  allowlist, ec_sys write_support + io; probe reasons incl.
  `experimental_disabled`/`fan_curve_profile_missing`/`fan_curve_profile_invalid`/
  `fan_curve_firmware_mismatch`/`ec_sys_not_loaded`/`ec_sys_write_support_disabled`/
  `ec_sys_io_missing`/`permission_denied`; schema mode/curve `risk="experimental"`,
  `persist="session_only"`; `validate_settings` top fan >= `min_top_fan`;
  `requires_experimental` allows safe `{"mode":"auto"}`; auto-first/verify exact curve
  bytes/manual-last apply with failure revert warnings/errors; retained revert handle
  across failed re-probes, best-effort revert when probe drops module, `on_shutdown`
  tries handle even if read fails; state decodes EC mode/curve/`curve_known` and reports
  `None` for unknown bytes; `RISK_NOTICE`; export/profile/restore); `system/module.py`
  (read-only Dashboard state, warnings, degraded/available recovery, redaction).
- `src/msi_center/clients/`: `dbus_client.py` (async `DaemonClient`, owner-verified
  signals, `DaemonTimeoutError`, 150s mutation timeout, error mapping incl.
  AccessDenied→NotAuthorized, profile import/export, auto-switch, boot restore, clear/
  status, raw `_call`), `cli.py` (`status`, `doctor`, `lighting`, `module`, `profile`,
  `automation`, `restore`, `migrate-katana-rgb`), `lighting_cli.py`, `module_cli.py`
  (schema-driven list/schema/state/set; parses curve `TEMP:FAN,...`; schema output marks
  `risk: experimental`; `--save` only passed/reported for `hardware_flash` schemas),
  `profile_cli.py`, `automation_cli.py`, `gui/bridge.py` (`DaemonGuiBridge`,
  `BridgeModuleController`, `BridgeLightingController`, `BridgeProfilesController`),
  `gui/session.py` (`Session`: connects off the GUI thread, retries, reloads the window
  after a daemon restart), `gui/model.py` (`ModuleModel`: one per module, shared by every
  view; instant writes, queueing, denied retry, read-back errors), `gui/labels.py`
  (wording, reasons and sensor grouping, no Qt), `gui/theme.py` (light/dark tokens),
  `gui/widgets.py`, `gui/motion.py` (animation rules and the Reduce motion choice),
  `gui/cooler.py` (Dashboard cooler drawing), `gui/parts.py` (memory, drive and
  battery drawings), `gui/usage.py` (CPU load, memory and storage from `/proc` and `statvfs`, no Qt), `gui/controls.py` (schema kind to control), `gui/curve.py` (fan curve
  editor), `gui/module_page.py` (`ModulePage` schema-driven fallback, `StagedPanel` for
  experimental settings with the risk notice, Performance/Battery/System Controls pages),
  `gui/dashboard_page.py`, `gui/profiles_page.py`, `gui/window.py`, `gui/app.py` (lazy
  PyQt6 import). `tests/msi_gui_preview.py OUTDIR [--dark] [--size WxH] [--scenario ...]`
  renders every page offscreen with fake data.
- `src/msi_center/data/boards/MS-1585.toml` (board metadata, kb_rgb 1462:1601, conflicts;
  deliberately no `[fan_curve]` offsets).
- `packaging/arch/`: `PKGBUILD` (single package with Python daemon/CLI/GUI deps,
  `python -m build --wheel --no-isolation` + `python -m installer`, installs contrib/
  docs/licenses, `backup etc/msi-center/config.toml`, `install=msi-center.install`;
  `source=` points to the GitHub release asset `.../releases/download/v1.0.1/
  msi-center-1.0.1.tar.gz` with pinned real sha256; AUR packaging is excluded from the
  source tarball), `.SRCINFO` synced by `makepkg --printsrcinfo`,
  `msi-center.install` (post_install/post_upgrade guidance; no sudo/systemctl in
  PKGBUILD).
- `scripts/build-release-tarball.sh`: deterministic release tarball builder using
  `git archive <ref> -- . ':(exclude)packaging'`, normalized root ownership/fixed
  mtime/sorted GNU tar and `gzip -n -9`; prints sha256; used for local
  `dist/msi-center-1.0.1.tar.gz` (gitignored).
- `docs/` release docs: `USER_GUIDE.md` (install, msi-ec setup, CLI/GUI, feature matrix,
  doctor/troubleshooting, conflicts, migration, fan-curve reset, board contribution),
  `RELEASE.md` (SemVer app + daemon API, release checklist, rollback, residual items),
  `MSI_KATANA_RGB_MIGRATION.md`; root `CHANGELOG.md`; `.github/ISSUE_TEMPLATE/`
  (redacted hardware bug report with `doctor --dump`, feature request, config); CI
  `.github/workflows/ci.yml` (Ubuntu Python 3.11/3.12 matrix + `arch-packaging` job
  with ruff/mypy/pytest, desktop-file-validate, systemd-analyze verify, namcap, SRCINFO
  diff and wheel build).
- `contrib/`: `msi-centered.service` (`Type=dbus`, `After=dbus.service
  power-profiles-daemon.service`, hardening safe for sysfs/hidraw; real debugfs/sysfs
  end-to-end root unit test still pending), `org.msicenter.conf` (Daemon1 method calls),
  `org.msicenter.policy` (3 actions; experimental `auth_admin_keep`), `70-msi-center.rules`
  (`uaccess` only), `config.toml` example (daemon/boot/automation/experimental keys,
  `fan_curves = false`).
- Tests: `tests/conftest.py` fixtures `reference_root` (MS-1585 observed state, no
  backlight LED), `healthy_root` (synthetic supported board incl. battery health + ADP1
  AC adapter; fake msi-ec scenarios by mutating files/dirs), `private_bus`,
  `daemon_factory` (daemon subprocess), `daemon_thread_factory` (in-process daemon
  thread with injected modules + optional `DaemonConfig`); helpers
  `msi_test_helpers.py`, `msi_trivial_module.py` (`TrivialModule` +
  `RecordingAuthorizer`), `msi_daemon_thread.py`. Test files cover backends/doctor/
  schema/stores/service/polkit/D-Bus/runtime/contrib/CLI/GUI/protocol/driver/module/
  migration, M4 modules, M5 (`test_m5_profiles.py`, `test_m5_automation.py`,
  `test_m5_restore.py`, `test_m5_cli.py`, `test_m5_gui.py`, `test_m5_audit_fixes.py`),
  M6 (`test_m6_foundations.py`, `test_m6_system_controls.py`,
  `test_m6_fan_thermal.py`, `test_m6_cli.py`, `test_m6_gui.py`) and M7
  (`test_m7_packaging.py`: version/API sync, PKGBUILD/.SRCINFO/install script layout,
  release-asset URL + real sha256 assertions, reproducible tarball script test (skips
  without git), packaging-file tests skip when packaging is absent from the release
  source tarball, desktop-file-validate/icon/XML, docs/changelog/templates/migration
  notice, CI packaging checks).

## D-Bus / service behavior notes

- Bus: `org.msicenter.Daemon`, object `/org/msicenter/Daemon`, interface
  `org.msicenter.Daemon1`; raw `dbus-fast` messages with JSON-string payloads. Methods:
  `GetInfo`, `GetStatus`, `ListModules`, `GetSchema`, `GetState`, `GetAllStates`,
  `Apply`, profile CRUD/import/export/apply, auto-switch get/set, boot restore
  get/set/clear, `GetRestoreStatus`, `Doctor`, `Rescan`. Signals: `ModuleStateChanged`,
  `DeviceChanged`, `ActiveProfileChanged`, `AutoSwitchTriggered`. Errors:
  `org.msicenter.Error.{NotAuthorized,Validation,Unavailable,Profile,Config,Backend}`.
- Polkit: `org.msicenter.apply`, `org.msicenter.profiles`,
  `org.msicenter.experimental` (`auth_admin_keep`). Experimental gates cover Apply,
  ApplyProfile, SaveProfile/ImportProfile, SetBootRestore (explicit modules and
  referenced profile), SetAutoSwitch (referenced profiles), with optional module
  `requires_experimental` refinement (`fan_thermal` `{"mode":"auto"}` is safe and uses
  `org.msicenter.apply`). All validation happens before authorization.
- Profiles/automation/restore behavior as in M5 (active flag, empty built-in placeholder
  warnings, fixed apply order + partial errors, auto-switch wins over restore, one async
  operation lock, PPD precedence/watcher recovery, pending-only capped restore retries,
  explicit user apply clears pending, resume persisted settings outrank boot profile,
  `ClearBootRestore`). Delete profile refused when referenced by automation/boot restore.
- M6 modules: `system_controls` settings bools/enums/int LED brightness (daemon
  persisted, read-back, partial capabilities, Fn/Win opposite check). `fan_thermal`
  settings `mode` enum auto/custom + `curve` experimental curve kind (session_only),
  readable state includes `experimental`, `risk_notice`, `curve_known`, warnings; safe
  auto patch uses apply Polkit; custom/curves require experimental auth and auto-first
  write/verify/manual-last with failure revert; clean shutdown `DaemonService.shutdown`
  reverts via retained handle even after failed re-probes/reads.
- Event-loop discipline: module apply/profile/restore/shutdown runs in `to_thread`;
  `RescanCoordinator` and restore/resume apply snapshots off loop; service state guarded
  by `threading.RLock`; signals emitted thread-safely via server loop.

## Immediate next work: external release + hardware/M3.5

M7 packaging/docs/1.0 artifacts and local release execution are prepared, tested and
audit-hardened (Audits 9–11). Local git repo/annotated `v1.0.1` tag/commits, reproducible
tarball, pinned sha256 and synced `.SRCINFO` exist; no remote/push yet. Remaining steps
require external access/hardware:
1. Upload the exact local `dist/msi-center-1.0.1.tar.gz` as the GitHub `v1.0.1` release
   asset (the PKGBUILD source URL is not live before this), configure remote, push `main`
   + annotated tag `v1.0.1`, publish release notes from `CHANGELOG.md`, observe GitHub
   Actions (including Arch packaging/namcap) green.
2. Publish `msi-center` to the AUR after the asset URL is live; run a clean
   Arch/CachyOS `makepkg -si` install, upgrade and uninstall check (state in
   `/var/lib/msi-center` and `/etc` backup preserved; no unowned files deleted).
3. The reference machine's `msi-ec` is updated (0.19). Run the hardware smoke checklist in
   `docs/RELEASE.md`: `doctor` `msi_ec_ready`, M4 performance/battery, M5
   auto-switch/boot/resume, M6 system controls and only a verified fan-curve profile in a
   controlled environment, physical Lighting HID/flash, root systemd unit end-to-end
   test including debugfs access if fan curves enabled. Never force configs or copy
   unverified offsets.
4. Publish the final migration notice in the old `msi-katana-rgb` repo using
   `docs/MSI_KATANA_RGB_MIGRATION.md` (never delete unowned files from the new package).
5. Keep residual hardware/external caveats truthful in README/CHANGELOG/release notes
   until validated.

## Lessons from audits (avoid regressions)

- Use `fullmatch`/`\Z` for name/key/release validators (Python regex `$` matches before
  trailing newline).
- Validate everything before Polkit side effects; schema bounds + module semantic
  validators run for profiles/import/boot restore/applies; stale invalid profile modules
  are skipped with warnings rather than failing whole profiles.
- Experimental gates must cover referenced profiles/config, not only inline settings
  (`SetAutoSwitch`/`SetBootRestore` load/validate/gate all referenced sections);
  automated applies reuse only already-authorized config. Safe revert patches may use a
  narrower action only via an explicit module hook validated by tests.
- Serialize restore/evaluate/apply/retry/profile-config work with one per-event-loop
  async lock; run blocking apply/restore/snapshot/shutdown work in `to_thread`; never
  hold locks across awaits doing hardware I/O on the event loop.
- Precedence tests: matching PPD rule > AC/battery; auto-switch rule > boot/resume
  restore; resume persisted last-applied daemon settings > boot profile. Reset
  automation tracking after restore and evaluate atomically; pending restore retries
  only pending modules, capped, cleared by explicit user applies.
- An all-skipped apply must not count as success or switch `active_profile`; built-ins
  are empty placeholders with no-op warning; active profile is readable via API/CLI/GUI.
- PPD watcher survives late start/owner changes (subscribe first, clear via `None` on
  owner loss, re-read property on new owner); signal watchers verify sender owner via
  `GetNameOwner` + `NameOwnerChanged`.
- Privacy/redaction: never read/export DMI serial/UUID or `HID_UNIQ`; Doctor always
  redacted; writes never create missing sysfs files (`O_CREAT` off) and reject
  non-printable control chars; battery start derived `end-10` consistently.
- M5/M6 lessons: experimental fan-curve writes must be auto-first, verify curve bytes
  exactly, engage manual last, revert auto on any failure with clear error/warning
  reporting, and retain revert handles across failed re-probes/read errors for shutdown
  retry. Fan-curve board profiles require exact `board_name` (no product fallback),
  firmware allowlists (`bios_versions`/`ec_fw_versions`), `verified = true`,
  non-overlapping registers, 2..8 points, bounds/`min_top_fan`; never ship untested
  offsets. State must decode actual EC values and expose `curve_known`/unknown mode
  instead of cached read-back claims. Reset docs must say restart (SIGHUP only rescans),
  remove `fan_thermal` from boot restore/auto-switch profiles, and full power-off/EC
  reset. Reference MS-1585 has no `msiacpi::kbd_backlight` LED (msi-ec registers it) so
  keep that fixture realistic. CPU/GPU temperature/fan byte layout assumptions and
  0..100 fan units must be hardware-verified before adding a board profile; extend the
  profile model for boards with different EC tables.
- Telemetry polling uses lightweight `collect_telemetry()`, generation guard, off-loop
  execution, throttled signals, and `DeviceChanged` only on structural changes (mutable
  current setting values excluded).
- Lighting protocol parity: 64-byte packets, max 13 keyframes, last keyframe time=100
  even for single color; steady per-zone select+effect pairs; animated
  select+effect(+save flash); write-only cached state resets on partial failure/
  unavailability; HID transport reopened per apply (resume renumbering safe).
- Never trust D-Bus signal senders; verify owner; scope D-Bus policy to `Daemon1`
  method calls; long Polkit timeout + cancellation + client timeout > Polkit;
  `AccessDenied` → `NotAuthorizedError`.
- UI future callbacks guard deleted Qt objects and coalesce pending refresh while busy;
  bridge cancels/awaits pending tasks on close; only changed GUI fields submitted;
  GUI/CLI never claim verified success on `ApplyResult` errors, distinguish partial/no-op
  outcomes, show unavailable reasons, and surface experimental risk notices.

- M7 release lessons: keep app SemVer (`__version__`/pyproject/PKGBUILD/changelog) and
  daemon API version (`API_VERSION`/interface) synchronized and documented separately;
  validate PKGBUILD syntax/metadata with `bash -n` + `makepkg --printsrcinfo` diff
  against `.SRCINFO`; keep PKGBUILD free of `sudo`/`systemctl enable` (print guidance in
  `.install`); validate desktop entry with `desktop-file-validate` and icon XML; never
  claim AUR publication/tagging or hardware validation until actually performed; keep
  release checksum replacement and clean-machine install/uninstall as explicit checklist
  items; issue templates must repeat the never-attach serial/UUID/HID_UNIQ rule.
- M7 release-execution lessons: a source tarball cannot contain its own sha256 inside a
  packaged PKGBUILD — exclude `packaging/` from the release tarball and pin the hash in
  `PKGBUILD`/`.SRCINFO` only; build reproducibly from the annotated tag with normalized
  tar metadata (`--sort=name`, fixed mtime/owner, `gzip -n`) so rebuilding yields the
  same checksum; point `source=` at the uploaded release asset, never GitHub's
  auto-generated tag archive; keep the exact asset-upload step explicit/pending until
  done; never write the real checksum into files included in the tarball (would change
  the hash); document M3.5 findings as source-inspection only without installing driver
  changes or touching EC.
- Release-execution lesson: a source tarball cannot contain PKGBUILD with its own
  sha256 (self-reference), so `scripts/build-release-tarball.sh` deterministically
  archives the tag excluding `packaging/`, uses sorted entries/fixed owners+mtime/
  `gzip -n -9` for reproducibility, and the packaging tests skip cleanly inside the
  extracted tarball. Never put checksum values in tarball-included docs either; they live
  in `PKGBUILD`/`.SRCINFO` (excluded) and `dist/*.sha256`. Pin GitHub *release asset*
  URL, not auto-generated `archive/refs/tags` (checksum can change); document upload as
  pending until the maintainer actually uploads the exact file. M3.5 research showed
  upstream `msi-ec` main 0.19 matches `1585EMS2.1` via truncation; record read-only
  source/issue findings with versions/commits, never modify DKMS/EC or claim hardware
  validation without smoke tests.
