# Roadmap

> Status: M1–M7 implemented/prepared test-first and M1–M7 audit-hardened (Audit 9 fixed
> M7 findings; Audit 10 covers release execution). Local release execution is done: git
> repository with annotated local `v1.1.0` tag (not pushed), reproducible release
> tarball with real sha256 in `PKGBUILD`/`.SRCINFO`, 518 passing tests. M3.5 is
> resolved on the reference machine (`msi-ec` 0.19, firmware `1585EMS2.111`, `doctor`
> reports `msi_ec_ready`). Hardware smoke testing for M4/M5/M6, GitHub push/CI, release-asset
> upload, namcap package verification, AUR publication, clean-machine package
> install/uninstall and old-repo migration notice remain external/hardware steps.
> Revised after Claude Opus 5.5 and Antigravity Gemini 4 Neon logical audits and a
> verification pass (see [AUDIT.md](AUDIT.md)).

## Milestone overview

| Milestone | Theme | Key deliverable |
|---|---|---|
| M0 | Plan & architecture | README, ARCHITECTURE, ROADMAP, audit log |
| M1 | Core foundation | Device/capability probe, backends (incl. `msi_wmi_platform` hwmon), read-only `doctor` + `status` CLI, fake-sysfs test harness |
| M2 | Daemon & D-Bus | `msi-centered` service, D-Bus API with `Apply` + polkit + `ModuleStateChanged` end-to-end, events, config, CLI via daemon |
| M3 | Lighting module migration | `msi-katana-rgb` features live in `msi-center` GUI/CLI via daemon |
| M3.5 / M4 prereq | EC firmware enablement | Upstream `msi-ec` support for the reference Katana EC firmware (or documented alternate test device) |
| M4 | Performance, Battery, Dashboard | Shift/fan modes, Cooler Boost, charge limit, Super Battery, interactive monitoring UI |
| M5 | Profiles & automation | Profile CRUD + Lighting section, auto-switch, bounded boot / resume restore |
| M6 | Advanced controls | Experimental fan curves, EC-exposed toggles, broader board profiles |
| M7 | Packaging & 1.0 | PKGBUILD/AUR, docs, CI, migration release of old repo |

## M0 — Plan and architecture

- Write README, architecture and roadmap documents.
- Logical audit by Claude Opus 5.5; record findings and resolutions in `docs/AUDIT.md`.
- Exit criteria: architecture, module boundaries, privilege model and roadmap agreed;
  open questions listed.

## M1 — Core foundation (read-only)

- Repository scaffolding: `pyproject.toml`, package layout, `ruff`/`mypy`/`pytest`
  configuration, license.
- Core: `DeviceIdentity` from DMI (never serial/UUID files), `DeviceSnapshot`,
  capability model, board-profile loader (metadata only), typed errors, logging.
- Backends: `dmi`, generic `sysfs` attribute reader, `msi_ec` probe (installed vs.
  loaded vs. rejected-firmware; loaded module file/version), `hwmon` including
  **`msi_wmi_platform`** (primary telemetry when msi-ec is unavailable),
  `power_supply`, `leds`, module-load state, `hidraw` enumeration (read-only).
- First CLI commands (read-only direct mode, no writes yet): `msi-center doctor
  [--dump]`, `msi-center status`.
- `doctor` checks: board identity, msi-ec device/attributes, kernel-log rejection
  (`msi_ec_unsupported_firmware`, read through the daemon/journal when available;
  direct unprivileged mode infers it from module installed in `modules-load.d` + not
  loaded + no platform device), loaded module source, permissions, udev rules (flags
  old `MODE=0666` rule and legacy files), `ec_sys write_support=1` / `isw` as high
  severity, competing tools/writers per resource (`mcontrolcenter`, `isw`, `openrgb`),
  PPD/TLP presence, HID keyboard controller. `msi-perkeyrgb` is not treated as a
  conflict for `1462:1601` (it targets SteelSeries per-key keyboards).
- Test harness: fake sysfs root fixtures (msi-ec working / absent / rejected-firmware /
  `msi_wmi_platform`-only / partial), DMI fixtures, unit tests, Arch-container CI.

Exit criteria: `msi-center doctor` runs unprivileged on the reference Katana and
correctly diagnoses the current state — kernel-log "firmware version is not supported"
via the daemon/journal when available, or via the documented inference fallback
otherwise — plus loaded module source and the `ec_sys write_support` finding;
`msi-center status` prints device identity plus temps/fans/battery from hwmon/power_supply
and msi-ec where present; tests pass in CI without hardware.

## M2 — Daemon, D-Bus, config and persistence

- `msi-centered` systemd service with single-instance lock, structured journal logging,
  graceful shutdown, re-probe on `SIGHUP`/udev events.
- Hardening implemented and **tested end-to-end** (real daemon writes fake/real sysfs
  path and opens `/dev/hidraw*` through the unit): no `ProtectKernelTunables=`, no
  `PrivateDevices=`, `DeviceAllow=char-hidraw rw`, `NoNewPrivileges=yes`,
  `ProtectHome=yes`, minimal `CapabilityBoundingSet`.
- D-Bus API (v1): `GetInfo`, `ListModules`, `GetSchema`, `GetState`, `GetAllStates`,
  `Apply`, `Rescan`, `Doctor`; polkit policy + D-Bus bus policy; `ModuleStateChanged`
  signal. `Apply`, polkit authorization and state-change signals are delivered
  end-to-end with one trivial built-in test module so M3 can rely on them; that module
  is test-only and excluded from release builds.
- Event sources: udev monitor (`python-pyudev` or netlink), power_supply/PPD signals,
  logind `PrepareForSleep` plumbing (behavior wired in M5), `SIGHUP`.
- Settings schema/validator engine and config loaders:
  `/etc/msi-center/config.toml` (admin-owned, daemon reads only),
  `/var/lib/msi-center/state.json`, `/var/lib/msi-center/profiles/`,
  `/var/lib/msi-center/automation.toml`.
- Shared async D-Bus client; migrate CLI read commands to the daemon; clear error when
  daemon is not running (including `systemctl enable --now msi-centered` hint).
- Decide ADR-006 (D-Bus stack) by prototyping daemon + CLI + PyQt6 client.

Exit criteria: daemon starts at boot, serves API, CLI works through it as an
unprivileged user; unit tests cover D-Bus validation/auth paths using a private bus;
`Apply` on the trivial module is verified for polkit allow **and** deny outcomes, and
`ModuleStateChanged` is observed by a client; hardening unit test passes (sysfs write +
hidraw open); development install works.

## M3 — Lighting module (migrate `msi-katana-rgb`)

- Port `src/keyboard.py` protocol into `modules/lighting/` as the `msi_4zone_v1` HID
  driver: feature-report packet builder, zone masks, effects (steady, breathing, color
  cycle, wave), speed, direction, save/load flash, bounds validation and golden-packet
  tests against captured protocol behavior. Enforce the real packet limit: 64-byte
  reports with 10 header bytes leave room for at most 13 color keyframes; reject more.
- Define Lighting settings schema: zones/colors, effect, speed, direction, apply
  temporary vs. save-to-flash; capability `lighting.keyboard_rgb_4zone`. Verification
  is `write_ack`/`none`: state is the daemon's cached last write marked unverified and
  "unknown" after boot until set.
- Daemon opens HID device as root and re-resolves the hidraw node on hotplug/resume;
  new udev rule is `uaccess` only. The `msi-center` package never deletes files it does
  not own; `doctor` flags legacy artifacts and an explicit root migration command
  (`msi-center migrate-katana-rgb`, with confirmation) removes
  `/etc/udev/rules.d/99-msi-katana-rgb.rules` (`MODE=0666`), `/opt/msi-katana-rgb`,
  `/usr/local/bin/msi-katana-rgb` and the legacy desktop entry so old and new rules are
  never both installed. Graceful status when device absent or permissions wrong.
- GUI app shell (PyQt6): sidebar from module registry, Lighting page ported from the
  existing `gui.py` (zone color buttons, presets, effect controls, apply/apply-save/
  turn-off, status/error display), threading so HID/D-Bus calls never block the UI
  thread. Polkit retry/cancel UX for denied `Apply`.
- CLI: `msi-center lighting get|set|off|presets` hand-written around the schema
  validator.

Exit criteria: feature parity with `msi-katana-rgb` v1.0.0 through the new GUI and CLI
as an unprivileged user on the reference Katana; save-to-flash persists across reboot;
state is honestly shown as unverified/unknown until written; no regression in protocol
packets; `doctor` flags the legacy 0666 rule and the explicit migration command removes
it and the old `/opt` install.

## M3.5 / M4 prerequisite — EC firmware enablement on the test machine

> **Resolved 2026-12-23:** `msi-ec-dkms-git r758.92102fc` (0.19) is installed and
> loaded; the notes below are the original investigation.
>
> **2026-12-21 research update:** the reference machine still runs the installed DKMS
> build `msi-ec-dkms-git r580.ecd3fbd` (module 0.12), which rejects the firmware
> (`Your firmware version is not supported!`); its exact allowlist includes
> `1585EMS2.110`/`1585EMS2.115` but not `1585EMS2.111`. Upstream `MControlSuite/msi-ec`
> main (`92102fc1`, 2026-12-15, module 0.19) truncates the EC version to
> `1585EMS2.1` and allows the Katana 15 B12 series family (`1585EMS2.1`, including
> `1585EMS2.111`), with PR #759 merged and hwmon fan RPM added; open issue #922 reports
> a B12VGK `1585EMS2.111` still rejected by an older driver. If the reference board's
> EC firmware is indeed `1585EMS2.1xx` (presumed from #922, unconfirmed because raw EC
> access was intentionally avoided and BIOS moved from `E1585IMS.10A` to
> `E1585IMS.311`), upstream 0.19 should accept it once updated — but it was **not
> installed or hardware-validated** here. Confirm EC firmware via `fw_version` after a
> normal driver update. Safe steps are documented in `docs/RELEASE.md` ("M3.5 upstream
> msi-ec investigation"); `doctor` still reports `msi_ec_unsupported_firmware` until
> the maintainer updates the driver.

- Keep the installed `msi-ec` updated through normal package/upstream channels; do
  not force `firmware=` parameters or copy another board's config.
- **Safety:** never force an arbitrary config merely because firmware names look
  similar — different EC memory maps can write to the wrong addresses. Only use configs
  approved or merged upstream for this EC firmware.
- Gate M4/M6 hardware testing on `msi-ec` loading on the reference machine, or arrange
  a second supported MSI test device. M4 implementation against fake sysfs is complete,
  but cannot be considered hardware-validated without smoke testing on at least one
  supported board. No `[fan_curve]` offsets are added for MS-1585 until hardware
  verification.

## M4 — Performance, Battery, Dashboard

- **Performance module:** read `available_shift_modes` / `available_fan_modes`; expose
  enum settings for `shift_mode`, `fan_mode`, bool `cooler_boost`; validate values
  against runtime lists; read-back verification; document mode interactions (e.g.
  Super Battery vs. shift mode) and record residuals; no dependency solver — fixed
  apply order with read-back reporting.
- **Battery module:** single `charge_limit` setting backed by
  `charge_control_end_threshold`; `charge_control_start_threshold` is derived by the
  `msi-ec` driver (end − 10, not by the EC itself) and shown read-only;
  `super_battery`; battery capacity/status/health display; warn on competing TLP/PPD
  configuration.
- **Dashboard / System module:** live temperatures (CPU/GPU/NVMe), fan speeds from
  `msi_wmi_platform` hwmon (and `msi-ec` when available, with units per backend),
  battery summary, current shift/fan/cooler state, device & firmware info, module
  health warnings; telemetry polling in daemon with throttled signal updates.
- GUI pages for Performance, Battery, Dashboard; CLI module commands; simple settings
  rendered from schema where no custom UI is needed.

Exit criteria: all write operations go through daemon + polkit, return read-back
values, reject invalid enums/ranges; GUI/CLI parity; tested on fake sysfs and smoke
tested on at least one msi-ec-supported board (reference board if M3.5 solved);
unavailable features are hidden with a clear reason (e.g.
`msi_ec_unsupported_firmware`).

## M5 — Profiles and automation

- Profile store CRUD with schema versioning; built-in read-only profiles + custom
  profiles in `/var/lib/msi-center/profiles/`; import/export TOML; `msi-center profile
  list|show|apply|save|delete`.
- Cross-module apply in the fixed core order (`performance → battery →
  system_controls → lighting → fan_thermal`), partial-failure report, read-back,
  warnings for unavailable capabilities. Wire the Lighting profile section here.
- Auto-switch engine: triggers from AC/battery power source (power_supply uevent and/or
  UPower/PPD signals), optional PPD profile changes; rules persisted in
  `/var/lib/msi-center/automation.toml` (via API; `/etc` stays admin-read-only);
  manual override semantics.
- Boot restore: restore settings configured through the API (`SetBootRestore`, stored
  in `/var/lib/msi-center/state.json`; `/etc/msi-center/config.toml` is only an
  admin-owned fallback default and is never written by the daemon) after a bounded wait
  (e.g. 15 s) for devices; missing hardware → degraded status and retries on
  `DeviceChanged`, never indefinite blocking.
- Suspend/resume: handle logind `PrepareForSleep`; after resume re-probe devices,
  reopen HID handles (hidraw number may change), re-apply restore state.

Exit criteria: applying a profile switches performance/battery/lighting together with
accurate result report; unplugging/replugging AC triggers configured profiles; settings
marked `daemon` are restored after reboot with bounded device wait and after
suspend/resume; boot/resume restore profile set via API (`SetBootRestore`, in
`state.json`) overrides the `/etc` fallback without the daemon ever writing `/etc`;
tests cover rule precedence, partial failures and resume handling.

## M6 — Advanced controls and broader coverage

> **Status:** implemented test-first against fake sysfs/ec_sys fixtures and audited
> (Audit 8). No untested `[fan_curve]` board offsets ship (MS-1585 has none and reports
> `fan_curve_profile_missing`); experimental fan curves are off by default, require
> admin config + verified firmware-matched board profile + Polkit `auth_admin_keep`,
> and revert to auto on failure/clean shutdown. M6 hardware smoke testing (including
> hardened-unit debugfs accessibility) remains pending alongside M3.5.

- **Fan & Thermal (experimental):** opt-in fan curves through `ec_sys` for explicitly
  profiled boards only, gated by config + polkit `auth_admin_keep`; monotonic curve and
  range validation; revert to auto on shutdown where possible; safety documentation and
  risk notice in UI; only ship offsets tested per board. If/when upstream `msi-ec`
  exposes fan curves, prefer that backend. `doctor` keeps flagging `ec_sys
  write_support=1` / `isw` as a competing raw-EC path.
- **Keyboard & System controls:** generic settings from probed `msi-ec` toggles —
  webcam on/off, webcam block, Fn/Win key swap, USB power share (where exposed),
  keyboard backlight brightness via `leds`. Requires M3.5 on the reference board.
- **Board profiles:** add tested boards from community `doctor --dump` reports;
  document contribution workflow. Additional RGB controllers only if a maintainer has
  hardware to test.

Exit criteria: experimental features are off by default and cannot be enabled without
explicit admin authorization; each shipped board profile has a test fixture or captured
report; guide explains risks and how to reset.

## M7 — Packaging, documentation, 1.0

> **Status:** release artifacts prepared (version 1.0.0, daemon API v1, production
> PKGBUILD/.SRCINFO/install script, desktop/icon, user/release docs, changelog,
> migration notice, issue templates, Arch CI job; 440 hardware-free tests). Local
> release execution completed: git repository initialized, annotated local `v1.0.0` tag
> created, reproducible source tarball built with real sha256 in PKGBUILD/.SRCINFO
> (release asset upload pending). Actual GitHub push/CI/release asset upload, AUR
> publication, clean-machine `pacman` install/uninstall, namcap observation and hardware
> smoke tests remain maintainer/hardware steps.

- Production `PKGBUILD` in `packaging/arch/` following Arch Python guidelines;
  `namcap` clean; `.desktop`, icons, systemd unit, polkit/D-Bus/udev files validated;
  `contrib/` installed to standard paths.
- Publish to AUR (`msi-center`, optional `msi-center-git`).
- User docs: installation, `msi-ec` setup, troubleshooting (`doctor`), feature matrix,
  conflicts with MControlCenter/`isw`+`ec_sys`/TLP/PPD/OpenRGB, migration from
  `msi-katana-rgb`.
- Final migration release/notice in `msi-katana-rgb` repo pointing to `msi-center`;
  optional compatibility launcher for one release cycle. The old `msi-katana-rgb`
  release/uninstaller removes its own files (`/etc/udev/rules.d/99-msi-katana-rgb.rules`
  with `MODE=0666`, `/opt/msi-katana-rgb`, legacy launcher/desktop entry); the new
  `msi-center` package never deletes unowned files — `doctor` flags legacy artifacts and
  `msi-center migrate-katana-rgb` removes them after confirmation.
- Release checklist, versioning (SemVer for daemon API + app), changelog, issue
  templates (including bug-report hardware dump template).

Exit criteria: clean install on Arch/CachyOS from package, service enabled and working,
1.0 tagged with documented API version and tested upgrade/uninstall path; legacy 0666
rule removed by explicit migration command or the old app's uninstaller, never left
alongside the new uaccess rule after documented migration.

## Risks and mitigations

| Risk | Mitigation |
|---|---|
| Reference EC firmware unsupported by `msi-ec` (blocks M4/M6 hardware testing) | M3.5 upstream contribution / alternate test device; `doctor` reason code; implement against fake sysfs in parallel; do not claim unsupported features |
| Kernel/EC interface differences between MSI boards and kernel versions, in-tree vs. DKMS subset | Runtime probing, fake-sysfs fixtures, board profiles as metadata only, loaded module source/version in `doctor`, upstream `msi-ec` collaboration |
| Competing writers (`mcontrolcenter`, `isw`/`ec_sys write_support=1`, `openrgb`, manual writes) | Single-writer daemon (best effort), per-resource conflict detection in `doctor`, high-severity flag for `ec_sys write_support`, documented supported setups |
| Write-only HID RGB protocol cannot be verified/read back | `verification` field (`write_ack`/`none`); cached last-write state marked unverified; "unknown" after boot until set; flash-save action explicit |
| Overly broad udev rule (`MODE=0666`) defeats daemon model | New `uaccess`-only rule; `doctor` flags legacy `99-msi-katana-rgb.rules`; explicit root migration command (or old app's uninstaller) removes it; package never deletes unowned files |
| Experimental EC/fan-curve operations can destabilize thermals or brick state | Off by default, schema bounds, polkit admin gate, tested per-board offsets only, revert-to-auto best effort, clear warnings |
| systemd hardening breaks sysfs/HID access | Explicit unit settings (no `ProtectKernelTunables`/`PrivateDevices`, `DeviceAllow=char-hidraw rw`), end-to-end unit test in M2 |
| Root daemon leaks private machine data via D-Bus | Never read serial/UUID files; `Doctor` always redacted; read methods expose only allowlisted fields |
| Scope creep / overengineering | 1.x trims: fixed apply order, hand-written CLI, no dependency solver, GPU module and tray deferred; milestones with exit criteria |
| No hardware access for contributors/CI | Fake sysfs/HID harness and golden tests; hardware smoke checklist; community `doctor --dump` reports |

## Deliberate deferrals (post-1.0)

- GPU/MUX control module — status/hints only if reliable kernel interfaces exist; no
  1.x promises.
- Tray / autostart client (desktop autostart of GUI can be handled by the DE; daemon
  handles restore).
- Per-key RGB protocols / OpenRGB duplication.
- Generated CLI and cross-module dependency solver.
- Windows/other distros — Arch-first per project goal.
