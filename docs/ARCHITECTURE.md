# Architecture

> Status: architecture with M1 (read-only core), M2 (daemon/D-Bus foundation), M3
> (Lighting module migration, CLI + PyQt6 GUI), M4 (Performance, Battery,
> Dashboard/System, telemetry polling, module CLI/GUI pages), M5 (Profiles &
> Automation: schema-versioned profiles, TOML import/export, profile/automation/restore
> CLI/GUI, auto-switch, bounded boot/resume restore) and M6 (experimental
> board-profiled ec_sys fan curves, system_controls toggles/LED backlight, board-profile
> workflow) and M7 (production Arch packaging, desktop/icon assets, user/release docs,
> changelog/migration notice, issue templates, Arch CI packaging validation; app 1.1.0,
> daemon API v1) prepared test-first and audit-hardened (Audit 9; Audit 10 release
> execution). Local release execution now includes git repository/annotated local tag
> `v1.1.0`, reproducible release tarball with real sha256 in PKGBUILD/.SRCINFO, and
> documented M3.5 upstream `msi-ec` 0.19 investigation. Actual GitHub push/CI/release
> asset upload, AUR publishing, namcap package verification and hardware smoke tests
> remain release/hardware operations. Revised after Claude Opus 5.5 and Antigravity
> Gemini 4 Neon audits (see [AUDIT.md](AUDIT.md)).

## 1. Scope and non-goals

**In scope**

- MSI laptops on Arch Linux and Arch-based distributions (CachyOS, Manjaro, ...).
- Control and monitoring of features exposed by the kernel (the `msi-ec` platform
  driver, either its in-tree subset or the DKMS build; `hwmon`, including the
  `msi_wmi_platform` device; `power_supply`; `leds`; HID/hidraw) plus the existing MSI
  Katana RGB HID keyboard protocol.
- CLI + PyQt6 GUI, backed by a single D-Bus daemon.
- Profiles, automation (AC/battery / power-profile triggers), boot and resume restore.
- Arch packaging (PKGBUILD / AUR), udev, systemd, D-Bus and polkit integration.

**Out of scope for 1.x**

- BIOS/EC firmware flashing, arbitrary EC memory writing, overclocking beyond EC modes.
- Non-MSI hardware, non-Linux operating systems.
- Re-implementing upstream kernel drivers. Device support for EC features is owned by
  upstream `msi-ec`; this project consumes it and contributes diagnostics/test data.
- Duplicating OpenRGB / per-key RGB protocols. The Lighting module owns the 4-zone
  Katana HID protocol; additional controllers are added only when a maintainer can test
  them, and coexistence with OpenRGB is documented via `doctor`.
- A GPU/MUX control module, tray client, generated CLI, and a cross-module dependency
  solver — deferred (see Roadmap).

## 2. Reference environment

Observed on the development machine (used as primary test target, not as a hardcoded
assumption):

- MSI Katana 15 B12VGK, DMI board `MS-1585`, CachyOS (Arch-based).
- HID `1462:1601` ("MysticLight MS-1565") for 4-zone keyboard RGB.
- `msi-ec` DKMS (`msi-ec-dkms-git`, `r580.ecd3fbd` = module 0.12
  until 2026-12-23, now `r758.92102fc` = 0.19, which works) is listed
  in `/etc/modules-load.d/msi-ec.conf` (and `msi.conf`), but 0.12 was rejected at
  boot: `msi_ec: Your firmware version is not supported!`. In that state there is **no**
  `/sys/devices/platform/msi-ec` device; this exact allowlist lacks
  `1585EMS2.111`. Upstream main 0.19 uses truncated `1585EMS2.1` family matching
  (2026-12-21 research, not installed/validated here). `doctor` must detect this state
  and report reason code `msi_ec_unsupported_firmware` until the driver is updated and
  validated.
- `msi_wmi_platform` is loaded and provides an hwmon device with working fan inputs
  (`fan1_input`, `fan2_input`), so basic telemetry works even without `msi-ec`.
- `isw` (`isw-ec_sys.conf`) loads `ec_sys` with `write_support=1` system-wide. This is
  a high-severity `doctor` finding (raw EC write access enabled for other tools).
- `mcontrolcenter-bin` and `openrgb` are installed, and the old
  `99-msi-katana-rgb.rules` currently grants `MODE="0666"` on the hidraw node — all
  competing writers / permission problems `doctor` must flag. `msi-perkeyrgb` is
  installed too, but it targets SteelSeries per-key keyboards, not the `1462:1601`
  controller on this machine, so it is not counted as a writer for this device.

The plan must not depend on these specific values: board IDs, PIDs and available
attributes vary by model and kernel version.

## 3. Design principles

1. **Single writer (best effort).** `msi-centered` is the only intended writer of
   hardware state (sysfs/HID/EC); GUI and CLI are unprivileged D-Bus clients. It cannot
   prevent other installed tools (`mcontrolcenter`, `isw`/`ec_sys`, `openrgb`, manual
   sysfs writes) from writing the same EC or HID node, so `doctor` detects competing
   writers and access paths per resource (EC, specific hidraw node, power_supply) and
   warns the user.
2. **Kernel-first, no raw EC poking by default.** Prefer `msi-ec` and standard kernel
   subsystems. Direct EC access (`ec_sys`) exists only behind an explicit experimental
   opt-in with per-board validation.
3. **Probe, don't assume.** At startup the daemon builds a `DeviceSnapshot` from DMI,
   sysfs presence, file contents, HID enumeration and kernel module state (including
   which module file/version loaded — in-tree or DKMS). Presence and readable values
   are the authority for capability support. Board profiles only carry metadata,
   quirks and labels; they can never assert a capability that the runtime probe did
   not find.
4. **Typed schema for validation and UI hints.** Each module declares its settings as a
   schema (validators, enums, ranges, units, risk level, persistence class). The daemon
   validates inputs against it and the GUI uses it for labels/simple controls. The CLI
   is hand-written (no code generation), and there is no cross-module dependency solver
   in 1.x: profile applies use a fixed order defined in core.
5. **Read-back where the hardware allows it.** Every `ApplyResult` carries
   `verification: read_back | write_ack | none`. Sysfs/EC modules verify by reading the
   attribute back. The Katana RGB HID protocol is write-only, so Lighting uses
   `write_ack`/`none`: state is the daemon's cached last successful write marked
   unverified, and "unknown" after boot until a write occurs. Success is never assumed
   from a write alone when read-back is possible.
6. **Modular and optional.** A missing dependency or unsupported device disables only
   the affected module (`available` / `degraded` / `unavailable` + reason); the rest of
   the application keeps working. PyQt6 is an optional extra for daemon/CLI installs.
7. **Safe by construction.** Allowlisted sysfs paths, enum/range validation before any
   write, bounded HID payloads, no arbitrary path/address inputs over D-Bus, no debug EC
   interface in production.
8. **Reuse prior art.** Learn from MControlCenter (mode auto-switch, fan-curve offsets),
   `msi-ec` (EC configurations), `msi-perkeyrgb` and OpenRGB; integrate instead of
   competing where a standard exists.

## 4. System architecture

```mermaid
flowchart TB
    subgraph Clients["Presentation / clients (unprivileged)"]
        GUI["GUI (PyQt6)<br/>app shell, sidebar, module pages"]
        CLI["CLI (msi-center)<br/>status · doctor · module · profile"]
        DCLIENT["Shared D-Bus client library"]
    end

    GUI --> DCLIENT
    CLI --> DCLIENT
    DCLIENT -->|system bus| BUS(("D-Bus<br/>org.msicenter.Daemon<br/>/org/msicenter/Daemon"))

    subgraph DaemonProc["msi-centered process (systemd system service, root)"]
        API["D-Bus API layer<br/>signature validation · polkit checks · audit log"]
        CORE["Core<br/>device snapshot · module registry · schema validator · config · fixed apply order"]
        POLICY["Automation engine<br/>trigger -> profile rules"]
        PROFILES["Profile store + resolver"]
        EVENTS["Event sources<br/>udev/power_supply · PPD · logind PrepareForSleep · SIGHUP"]
        subgraph Mods["Modules (1.x)"]
            SYS["system"]
            LIGHT["lighting<br/>(msi-katana-rgb)"]
            PERF["performance"]
            BATT["battery"]
            THERM["fan_thermal"]
            CTRL["system_controls"]
        end
        API --> CORE
        CORE --> POLICY
        CORE --> PROFILES
        CORE --> EVENTS
        CORE --> SYS & LIGHT & PERF & BATT & THERM & CTRL
    end

    BUS --> API

    subgraph Backends["Backends"]
        DMI["dmi"]
        SYSF["sysfs / msi_ec"]
        HWM["hwmon (incl. msi_wmi_platform)<br/>power_supply · leds"]
        HIDB["hidraw (hidapi)"]
        ECS["ec_sys (experimental, opt-in)"]
        SYSINFO["procfs / sysfs / module state"]
        UDEV["udev monitor · logind (D-Bus)"]
    end

    SYS --> SYSINFO & DMI & HWM
    LIGHT --> HIDB
    PERF --> SYSF
    BATT --> SYSF & HWM
    THERM --> SYSF & HWM & ECS
    CTRL --> SYSF & HWM
    EVENTS --> UDEV
    Backends --> HW[(MSI laptop / EC / HID)]
```

### 4.1 Layer responsibilities

| Layer | Package | Responsibility |
|---|---|---|
| Backends | `msi_center.backends` | Pure I/O wrappers around DMI, sysfs attributes, `msi_wmi_platform`/hwmon, power_supply, leds, HID and procfs. Path/root injectable for tests. No policy, no module knowledge. |
| Core | `msi_center.core` | Device identity and capability snapshot, module registry, settings schema/validator, config, profiles, automation rules, event bus, logging, errors. |
| Modules | `msi_center.modules.<name>` | Feature logic and capability-to-settings mapping. May add a PyQt6 page; must not talk to D-Bus or open sysfs paths directly. |
| Daemon | `msi_center.daemon` | Long-running process, D-Bus object tree, polkit authorization, startup/shutdown, boot/resume restore, single-instance lock. |
| Clients | `msi_center.clients` | Shared D-Bus client; hand-written CLI commands; PyQt6 app shell and pages. |

### 4.2 Module contract

A module is a Python package exposing one `Module` implementation registered through a
**static registry** in `msi_center.modules.__init__` (no third-party entry-point
discovery in 1.x; keeps the attack surface and startup behaviour predictable).

```python
class Module(Protocol):
    name: str                     # stable id, e.g. "lighting"
    title: str                    # human label
    description: str
    requires: tuple[str, ...]     # backend/dependency keys, e.g. ("hidraw", "hidapi")
    provides_ui: bool             # optional PyQt6 page

    def probe(self, ctx: DeviceContext) -> ModuleStatus: ...
    def schema(self) -> SettingsSchema: ...
    def get_state(self) -> ModuleState: ...
    def apply(self, patch: Mapping[str, Any], opts: ApplyOptions) -> ApplyResult: ...
    def export_profile(self) -> Mapping[str, Any]: ...
    def on_profile(self, settings: Mapping[str, Any], opts: ApplyOptions) -> ApplyResult: ...
    def on_boot_restore(self, saved: Mapping[str, Any]) -> ApplyResult: ...
```

- `ModuleStatus`: `available | degraded | unavailable`, reason codes
  (`msi_ec_missing`, `msi_ec_unsupported_firmware`, `permission_denied`,
  `dependency_missing`, `unsupported_device`, ...), and
  `capabilities: dict[str, CapabilitySummary]`.
- `SettingsSchema`: list of `SettingSpec` records: `key`, `kind` (`bool`, `enum`, `int`,
  `range`, `color`, `list`, `duration`), constraints (`min`/`max`/`step`/`choices`),
  `unit` (e.g. `°C`, `RPM`, `%` — never assume a unit that the backend does not
  guarantee), `label`, `description`, `risk` (`normal`, `experimental`), `persist`
  (`hardware_flash`, `daemon`, `session_only`), `live_apply`.
- `ApplyResult`: `requested`, `applied`, `read_back`, `verification`
  (`read_back | write_ack | none`), `warnings`, `errors`; partial failure is explicit
  and never reported as full success.
- Modules receive a `DeviceContext` (backend handles + capability snapshot) from the
  daemon. They never construct sysfs paths from user input; backends expose named
  attributes discovered at probe time.
- `export_profile` / `on_profile` / `on_boot_restore` are wired for all release modules;
  Lighting's profile section is active since M5.
- 1.x applies profile sections in a fixed, documented core order (currently
  `performance → battery → system_controls → lighting → fan_thermal`, then
  alphabetical); modules report read-back state after all applies, and cross-effects
  (e.g. Super Battery vs. shift mode) are documented per board/module rather than solved
  generically. Per-module apply exceptions are caught and reported as profile errors so
  the remaining modules still run; `active_profile`/`ActiveProfileChanged` only change
  when a planned module succeeded (or the profile has no runnable sections).
- `DeviceContext` carries the immutable `DeviceSnapshot` plus the daemon `HostSystem`;
  modules use allowlisted backend wrappers (`MsiEcBackend`, `power_supply` helpers) and
  never accept raw paths from requests.

### 4.2.1 M4 modules (Performance, Battery, Dashboard/System)

- **Performance (`performance`)**: probes msi-ec `available_shift_modes` /
  `available_fan_modes` and presence of `cooler_boost`; builds schema enums from the
  runtime lists (no hardcoded mode names), validates values against fresh runtime lists
  at apply time, writes only allowlisted attributes (`shift_mode`, `fan_mode`,
  `cooler_boost`) via `MsiEcBackend`, and verifies every write with read-back
  (`verification="read_back"`, `read_back` actual values, explicit mismatch and partial
  write errors). Settings use `persist="daemon"`. When Super Battery is active a
  shift-mode apply includes a warning instead of a dependency solver. Capabilities are
  namespaced (`performance.shift_mode`, `performance.fan_mode`,
  `performance.cooler_boost`). Unavailable reasons: `msi_ec_unsupported_firmware`,
  `msi_ec_missing`, `msi_ec_not_loaded`, `msi_ec_no_device`,
  `msi_ec_attributes_missing`, `permission_denied`; partial EC attribute sets expose only
  the present capabilities (or are unavailable when none are present).
- **Battery (`battery`)**: single `charge_limit` setting (0..100, `persist="daemon"`)
  backed by `charge_control_end_threshold`; `charge_control_start_threshold` is derived
  by the msi-ec driver as `end - 10` (clamped at 0) and shown read-only as
  `charge_start`/capability `start_threshold`; optional `super_battery` bool backed by
  msi-ec; battery summary carries capacity, status and health percentage. Apply
  validates ranges/types, writes through the allowlisted power_supply helper and
  verifies read-back. Competing TLP/power-profiles-daemon detection adds warnings in
  state and apply results; enabling Super Battery adds a shift-mode override warning.
  Partial capability support is allowed (only charge limit or only Super Battery);
  unavailable on the reference Katana with reason `msi_ec_unsupported_firmware` when a
  system battery lacks thresholds and EC support is missing.
- **Dashboard / System (`system`)**: read-only module (empty schema) that exposes live
  temperatures/fans (hwmon incl. `msi_wmi_platform` RPM and msi-ec `%` with per-backend
  units), battery summary, current shift/fan/cooler/Super Battery state, device/BIOS/
  kernel/board-profile/msi-ec firmware info and high/medium `doctor` health warnings.
  Unavailable telemetry results in `degraded` + `telemetry_unavailable` rather than a
  crash.
- **Telemetry polling**: `daemon/telemetry.py:TelemetryPoller` runs in the daemon
  (default 1 s), collects lightweight telemetry off the event loop via `to_thread`
  (`core.snapshot.collect_telemetry()` refreshes hwmon, power_supply and msi-ec
  attributes/readings while preserving static DMI/module/udev/tool/hidraw probe fields
  from the last full snapshot — no per-tick `modinfo` or `/proc`/pipe scans), and applies
  it via `DaemonService.apply_telemetry()` also off the event loop. Snapshot generation
  counters discard stale poll results that would overwrite a newer `Rescan`. The service
  caches the newest snapshot, refreshes Dashboard/Battery state, emits `DeviceChanged`
  only on structural changes (mutable current setting values such as `shift_mode`,
  `fan_mode`, `cooler_boost`, `super_battery`, and charge-limit values are excluded
  from the structural key; their presence and `available_*_modes` remain structural),
  and emits `ModuleStateChanged` for `system` only when the telemetry payload changes
  and the throttle interval (`telemetry_min_interval`, injectable clock for tests) has
  elapsed. Static telemetry produces no repeated signals; clients read state on demand
  or react to signals rather than polling the bus in a tight loop. `Apply`/`ApplyProfile`
  run blocking module I/O in `asyncio.to_thread` and refresh cached telemetry/status
  immediately after successful writes.

### 4.2.2 M5 profiles, automation and restore behavior

- **Profiles:** stored TOML carries `schema_version = 1`; unsupported/unknown metadata
  is rejected. Built-ins (`balanced`/`quiet`/`max`) are read-only empty placeholders;
  applying a profile with no applicable settings emits a warning and does not switch
  `active_profile`. Custom profiles live in `/var/lib/msi-center/profiles/`.
  `ListProfiles`/`GetProfile` include `schema_version` and an `active` flag.
  `SaveProfile` accepts optional `schema_version` and validates every module section
  against the live schema (plus optional module semantic validators, e.g. Lighting
  steady colour/zone count) before Polkit; `ImportProfile` parses TOML (64 KiB cap) and
  applies the same validation/Polkit rules; `ExportProfile` returns `schema_version` and
  canonical TOML. CLI `profile list|show|apply|save|import|export|delete` is a thin
  daemon client; `show --toml`/`export` share the TOML dump, `export --output` refuses
  to overwrite without `--force`, and apply reports errors/warnings with non-zero exit
  and distinguishes partial success ("Applied with errors") from no-op ("No settings
  applied"). Deleting a profile referenced by automation rules or boot restore is
  refused; deleting the active profile clears `active_profile`.
- **Auto-switch:** `/var/lib/msi-center/automation.toml` stores `on_ac`, `on_battery`
  and optional `on_ppd_profile` (mapping `power-saver`/`balanced`/`performance` to a
  profile). `SetAutoSwitch` validates every referenced profile against the current
  schema and requires `org.msicenter.experimental` when any referenced profile contains
  experimental settings. Power source detection uses `power_supply` adapters' `online`
  attributes with a battery `status` fallback (`Charging`/`Full` → AC, `Discharging` →
  battery); PPD changes come from an owner-verified D-Bus `PropertiesChanged` watcher
  that tolerates PPD starting late, reports `None` to clear the PPD match on owner loss,
  and re-reads `ActiveProfile` when a new owner appears. udev rescans and telemetry
  polls refresh the snapshot (`ac_online` is structural) and run
  `DaemonService.process_post_snapshot()`. Rule precedence: a matching
  `on_ppd_profile` rule wins over `on_ac`/`on_battery`; unmatched PPD values fall back
  to AC/battery. Internal automated applies reuse profiles already validated and
  authorized when stored (no interactive Polkit), persist `active_profile`, and emit
  `AutoSwitchTriggered(rule, profile)`. Restore, evaluation, retries, profile applies
  and clears are serialized with a per-event-loop async operation lock. An all-skipped
  apply is not marked done, does not switch the active profile and retries later. A
  manual `ApplyProfile` overrides the current trigger until the trigger changes; with
  `[automation] manual_override = false` in admin config, manual applies are not
  protected and the next post-snapshot evaluation re-applies the active rule. Unchanged
  triggers that already applied are skipped, while failed applies retry on a later
  post-snapshot pass. **Auto-switch rules win over boot/resume restore** when both are
  configured.
- **Boot/resume restore:** restore plan precedence for boot is last-applied `daemon`
  settings in `state.json` < restore profile sections < explicit
  `boot_restore.modules`; API-set `SetBootRestore` config overrides the `/etc` fallback
  profile and the daemon never writes `/etc`. `SetBootRestore` validates referenced
  profile sections and requires `org.msicenter.experimental` for experimental settings
  in either the profile or explicit modules. Boot restore runs as a background daemon
  task after the bus is served, waits a bounded 15 s (configurable at the service API
  for tests) for unavailable planned modules while re-probing, then applies available
  modules via `on_boot_restore` in fixed order and evaluates auto-switch rules so the
  active rule wins. Missing modules keep restore status `degraded` +
  `GetRestoreStatus` details (including `attempts`/`retries`) and are retried on
  subsequent `DeviceChanged` post-snapshot passes — only the pending modules, capped at
  `MAX_RESTORE_RETRIES` (5), and an explicit user Apply/ApplyProfile for a module clears
  it from the pending list. Missing profiles become warnings, not crashes. Resume
  (`restore_after_resume`) always re-probes devices first (hidraw node numbers may
  change; Lighting reopens transports per apply), applies restore state with
  last-applied persisted daemon settings taking precedence over the boot profile, then
  re-evaluates auto-switch rules. Restore/rescan snapshot application runs off the event
  loop. `ClearBootRestore` removes API-set restore config so the `/etc` fallback applies
  again.

### 4.2.3 M6 experimental fan curves and system controls

- **System Controls (`system_controls`):** probes `msi-ec` attributes `webcam`,
  `webcam_block`, `fn_key`, `win_key`, `usb_power_share` and a keyboard backlight LED
  (`*::kbd_backlight`, preferring `msiacpi::kbd_backlight`); exposes only present
  capabilities as a dynamic schema (bools, `left`/`right` enums, LED brightness int
  0..max_brightness). Writes use the expanded `MsiEcBackend` allowlist and validated
  `write_led_brightness` helper with read-back verification, mismatch/partial errors,
  daemon persistence, profile/restore support and honest unavailable reasons; profiles
  reject contradictory `fn_key == win_key` pairs before authorization. Partial systems
  expose only available settings with a warning (e.g. synthetic LED-only root). The
  reference `MS-1585` fixture/machine has no msi-ec toggles and no
  `msiacpi::kbd_backlight` LED while msi-ec rejects the firmware (that LED is registered
  by the msi-ec driver), so `system_controls` honestly reports unavailable until M3.5.
- **Fan & Thermal (`fan_thermal`, experimental):** uses `ec_sys` only for boards with an
  explicit verified `[fan_curve]` section in their board profile; no offsets are shipped
  for the reference `MS-1585`. Probe reasons: `experimental_disabled` (default when
  `[experimental] fan_curves` is false or absent), `fan_curve_profile_missing`,
  `fan_curve_profile_invalid`, `fan_curve_firmware_mismatch` (profile
  `bios_versions`/`ec_fw_versions` allowlist does not match), `ec_sys_not_loaded`,
  `ec_sys_write_support_disabled`, `ec_sys_io_missing`, `permission_denied`.
  `DeviceContext` carries the daemon `DaemonConfig` so modules can check admin-owned
  gates. Schema settings `mode` (`auto`/`custom`) and `curve` (2..N points, profile
  temperature bounds, 0..100 fan, strictly increasing temperatures, non-decreasing fans,
  profile `min_top_fan` minimum at the hot end) are `risk="experimental"`,
  `persist="session_only"`. An allowlisted `EcSysFanCurveBackend` performs bounded byte
  I/O (offsets 0..255, no file creation, <=256-byte space). Applying a custom curve
  requires `org.msicenter.experimental` (`auth_admin_keep`) and uses safe order: switch
  to auto and verify → write padded curve bytes and verify exact read-back → write and
  verify manual mode last; any error/mismatch reverts to auto and reports the revert.
  The safe `{"mode": "auto"}` patch only requires `org.msicenter.apply`. State decodes
  the EC mode/curve honestly (`curve_known`, `mode: null` for unexpected bytes);
  read-back mismatches/partial errors are explicit and state/GUI surface a risk notice.
  A revert handle survives failed re-probes (best-effort revert when a probe drops the
  module and retry at shutdown even if reads fail); `FanThermalModule.on_shutdown` via
  `DaemonService.shutdown` in the daemon finally path best-effort reverts manual mode
  to auto. Profiles/import/boot restore/auto-switch referenced profiles inherit the
  experimental Polkit gate (with the safe auto-only exception). Crash/forced-kill
  residual risk is documented in README; `doctor` keeps flagging raw
  `ec_sys write_support=1`.
- **Board profiles:** optional `[fan_curve]` loader requires `verified = true`,
  validates register/mode values (0..255, auto != manual), point limit (2..8),
  non-overlapping mode/curve registers within 256 bytes, temperature bounds (0..150,
  min < max), `min_top_fan` (0..100) and non-empty `bios_versions`/`ec_fw_versions`
  allowlists. Unverified/malformed sections raise `ProfileError`; bundled profiles are
  all parsed in tests. Fan-curve profiles are matched only by exact `board_name`
  (product-name fallback strips `fan_curve`) and firmware allowlists are checked at
  probe. The fixed interleaved `[temp, fan]` byte layout and 0..100 fan-percent
  assumption must be verified per board; contributing boards needing different EC
  tables requires extending the profile model. Contribution workflow and reset guidance
  live in README.

### 4.3 Device probe and capability discovery

Startup sequence in the daemon (and on-demand in `msi-center doctor`):

1. Read DMI identity: `sys_vendor`, `product_name`, `product_version`, `board_name`,
   `bios_version`. **Never read** `board_serial`, `product_serial`, `product_uuid` or
   other root-only identifying files.
2. Resolve optional board profile by `board_name` (e.g. `MS-1585`) from
   `msi_center/data/boards/*.toml`; product-name fallback is metadata-only and never
   carries `[fan_curve]` EC offsets (those require an exact board match plus matching
   BIOS/EC firmware allowlist).
3. Probe kernel interfaces:
   - `/sys/devices/platform/msi-ec/` attributes and their values
     (`available_shift_modes`, `available_fan_modes`, `shift_mode`, `fan_mode`,
     `cooler_boost`, `super_battery`, `webcam`, `webcam_block`, `fn_key`, `win_key`,
     `fw_version`, `fw_release_date`, cpu/gpu realtime temp & fan speed, ...). Fan
     speed units come from the backend definition (some ECs report a percentage, not
     RPM — do not label it RPM unless verified for that backend).
   - Module state for `msi-ec`: installed vs. loaded vs. rejected. The root daemon
     is the intended reader of the kernel journal (ordinary users usually cannot run
     `dmesg` or `journalctl -k`) and will report `msi_ec_unsupported_firmware` when the
     log contains `msi_ec: Your firmware version is not supported!`. The M1/M2
     implementation currently infers it: module installed and listed in
     `modules-load.d`, but not loaded and no platform device. Record which module
     file/version loaded (in-tree vs. DKMS from `updates/dkms`).
   - `power_supply` batteries: `charge_control_end_threshold` (exposed as a single
     `charge_limit` setting; `charge_control_start_threshold` is derived by the
     `msi-ec` driver as end − 10 and shown read-only), capacity/status/health.
   - `hwmon`, including the `msi_wmi_platform` device (`fan1_input`, `fan2_input`, ...),
     temperatures, battery, NVMe, Wi-Fi. This is the primary telemetry path when
     `msi-ec` is unavailable.
   - `leds`: keyboard backlight (`msiacpi::kbd_backlight` etc.).
   - HID enumeration for known RGB controller IDs from board profiles / built-in
     table (e.g. `1462:1601`); verify the device opens (permission check). Re-resolve
     the HID node on hotplug/resume because the `/dev/hidrawN` number can change.
4. Build an immutable `DeviceSnapshot` (with timestamp) and per-module status. Cache it;
   re-probe on udev `change`/`add` events, daemon `SIGHUP`, resume, or D-Bus `Rescan()`.
5. Emit `DeviceChanged` if the snapshot materially differs; clients re-render.

Capability keys are namespaced (`performance.shift_mode`, `battery.charge_limit`,
`lighting.keyboard_rgb_4zone`, ...). Values include availability, current value where
readable, allowed enum values, unit, and source path.

### 4.4 Board profiles

`src/msi_center/data/boards/<board>.toml`, keyed by DMI `board_name`:

```toml
[board]
id = "MS-1585"
products = ["Katana 15 B12VGK", "Katana 15 B12VFK"]
notes = "Reference development board. EC firmware requires msi-ec upstream support; see issue tracker."

[lighting.kb_rgb]
protocol = "msi_4zone_v1"
vid = "0x1462"
pid = "0x1601"

[quirks]
suggested_external_conflicts = ["mcontrolcenter", "isw", "openrgb"]

# Illustrative schema example only (hardware-verified offsets are required;
# MS-1585 does not ship a [fan_curve] section and the BIOS version below is a placeholder).
[fan_curve]
verified = true
mode_register = "0x2c"
auto_value = "0x0d"
manual_value = "0x0c"
curve_register = "0x30"
max_points = 5
temp_min = 40
temp_max = 90
min_top_fan = 80
bios_versions = ["E1585IMS.10A"]  # placeholder example only
ec_fw_versions = []
```

Profiles are optional; an unknown board still works with generic probing and `doctor`
suggests contributing a profile/diagnostics dump. Board profiles do not contain EC
configurations or fan-curve offsets — those belong upstream in `msi-ec`.

## 5. Daemon and D-Bus

- **Process:** `msi-centered.service`, systemd system service, runs as root.
  Single-instance lock `/run/msi-center/daemon.lock`, restart policy `on-failure`.
  Unit is `Type=dbus` / `BusName=org.msicenter.Daemon`. Hardening: **no**
  `ProtectKernelTunables=` and **no** `PrivateDevices=` (they break sysfs writes and
  `/dev/hidraw*`), `DevicePolicy=closed` + `DeviceAllow=char-hidraw rw`,
  `CapabilityBoundingSet=CAP_SYS_PTRACE` (for hidepid `/proc` diagnostics),
  `SupplementaryGroups=systemd-journal`, `NoNewPrivileges=yes`, `ProtectHome=yes`,
  `ProtectSystem=strict`; `ReadWritePaths` only for `/var/lib` state and `/run` lock.
  Static checks and `systemd-analyze verify` are tested; a real root-level systemd
  end-to-end test (sysfs write + `/dev/hidraw*` open through the unit) remains a
  pre-release verification item.
- **Bus name:** `org.msicenter.Daemon`, object `/org/msicenter/Daemon`, interface
  `org.msicenter.Daemon1`. D-Bus policy allows only root to own the name; any local
  user may call read methods (none expose serials/UUIDs); mutating methods perform
  polkit checks inside the daemon. The M2 implementation uses `dbus-fast` raw
  `Message` calls (sender available for polkit) with JSON-string payloads and
  `AddMatch`-based signal subscriptions (`clients/dbus_client.py`).
- **Representative API** (all complex results are JSON text on the wire; `GetStatus`
  returns the `status_dict` payload used by the CLI):

| Method | Purpose |
|---|---|
| `GetInfo() -> dict` | daemon version, API version, device identity summary (no serials) |
| `ListModules() -> list[ModuleInfo]` | id, title, status, reason, capabilities |
| `GetSchema(module) -> schema` | typed settings description |
| `GetState(module) -> dict` | current read-back or cached state with verification flag |
| `GetAllStates() -> dict` | dashboard snapshot |
| `Apply(module, patch, options) -> ApplyResult` | validate + write + read back / cached state |
| `ListProfiles() / GetProfile(name) / SaveProfile(name, data) / DeleteProfile(name)` | profile CRUD (payloads include `schema_version` and `active`; deletion refused when referenced by automation/boot restore) |
| `ImportProfile(name, toml) / ExportProfile(name)` | TOML profile import/export through the daemon (64 KiB cap, schema validation) |
| `ApplyProfile(name, options) -> ApplyResult` | apply across modules in fixed order |
| `SetAutoSwitch(config) / GetAutoSwitch()` | automation rules (stored in `/var/lib`; includes nested `on_ppd_profile`) |
| `SetBootRestore(config) / GetBootRestore() / ClearBootRestore()` | boot/resume restore profile stored in `state.json` (overrides `/etc` admin fallback; clear returns to fallback) |
| `GetRestoreStatus()` | current restore state (`idle`/`applied`/`degraded`, pending modules, warnings/errors, attempts/retries) |
| `Doctor(include_dump: bool) -> dict` | always-redacted diagnostics and conflict report |
| `Rescan()` | force hardware re-probe |

- **Signals:** `ModuleStateChanged(module, state)`, `DeviceChanged()`,
  `ActiveProfileChanged(name)`, `AutoSwitchTriggered(rule, profile)`. Resume re-probe
  runs `restore_after_resume` as a background task; post-snapshot hooks in
  `RescanCoordinator`/`TelemetryPoller` drive auto-switch and `DeviceChanged` restore
  retries.
- **Errors:** D-Bus errors map from typed daemon exceptions (`NotAuthorized`,
  `ValidationError`, `Unavailable`, `BackendError`); messages are user-readable.
- **Polling:** read-only telemetry (temps/fans/battery/Dashboard state) is polled by
  `TelemetryPoller` at a modest interval (default 1 s, M4), cached in `DaemonService`,
  and emitted as throttled `ModuleStateChanged` signals only when the payload changes;
  writes are event-driven. Clients subscribe to signals rather than polling the bus in a
  tight loop.
- **CLI without daemon:** fails with a clear message and systemd unit hint. A
  root-only `--direct` developer mode may exist behind an explicit flag, documented as
  not for normal use, to avoid two writers. Module configuration uses the generic
  schema-driven `msi-center module list|schema|state|set` commands (M4) alongside the
  hand-written `status`, `doctor`, `lighting` and migration commands.
- **Polkit actions:** `org.msicenter.apply` (allow active local user),
  `org.msicenter.profiles` (allow active local user), and
  `org.msicenter.experimental` (`auth_admin_keep`) gating experimental fan-curve /
  `ec_sys` operations. Policy files ship in `contrib/`.
- **M2 scope:** `Apply`, polkit, `ModuleStateChanged` are delivered end-to-end with a
  test-only trivial module in M2 (excluded from release builds), before the Lighting
  GUI depends on them.

## 6. Configuration, profiles and persistence

| Path | Owner | Content |
|---|---|---|
| `/etc/msi-center/config.toml` | admin (pacman `backup=()`) | read-only admin defaults: enabled modules, fallback boot profile, logging level |
| `/var/lib/msi-center/automation.toml` | daemon (root) | auto-switch rules changed through the API (never written to `/etc`) |
| `/var/lib/msi-center/profiles/*.toml` | daemon (root) | named profiles (built-ins merged in code with custom files) |
| `/var/lib/msi-center/state.json` | daemon (root) | active profile, boot/resume restore profile (API-set), last applied daemon-persisted settings; Lighting's unverified write cache stays in module memory only |
| `/run/msi-center/daemon.lock` | daemon | single-instance lock |
| `~/.config/msi-center/gui.toml` | user | window geometry, theme, last page |

- **Admin experimental gates:** `/etc/msi-center/config.toml` may contain
  `[experimental] fan_curves = true|false` (default false); this only unlocks the
  experimental fan-curve module on verified board profiles, and applying it still
  requires `org.msicenter.experimental` (`auth_admin_keep`).
- **Persistence classes** in every `SettingSpec`:
  - `hardware_flash`: persisted by device (e.g. RGB save-to-flash). Daemon does not
    duplicate it; UI offers "Apply" vs. "Apply & Save to flash".
  - `daemon`: not hardware-persistent; stored in `state.json` / active profile and
    re-applied by `on_boot_restore`.
  - `session_only`: never persisted in `state.json` daemon snapshots (temporary
    previews, fan-curve test mode); explicit profiles/restore/auto-switch configs can
    still re-apply them if the user adds them there, so reset guidance says to remove
    `fan_thermal` from those too.
  - M4 Performance (`shift_mode`, `fan_mode`, `cooler_boost`) and Battery
    (`charge_limit`, `super_battery`) settings are `daemon`-persisted in `state.json`
    with read-back verification; Lighting remains `hardware_flash`.
- **Boot/resume restore settings:** configured through the API (`SetBootRestore`) and
  persisted in `state.json`; `/etc/msi-center/config.toml` only supplies an admin-owned
  fallback default. The daemon never writes `/etc`.
- **Profiles:** TOML with `schema_version = 1` and per-module sections. Built-in
  read-only profiles (`balanced`, `quiet`, `max`) are currently empty placeholders plus
  user profiles in `/var/lib`. Applying a profile skips unavailable/invalid stale
  capabilities with warnings, catches per-module failures and reports errors/read-back
  results, and warns without switching the active profile when nothing is applicable;
  the Lighting profile section is wired. Import/export is canonical TOML through the
  D-Bus API, CLI and GUI Profiles page. Profile CRUD is available on the CLI
  (`profile ...`); automation/restore config has `automation show|set` and
  `restore show|set|clear|status` CLI commands plus GUI controls.
- **Auto-switch:** rules map trigger → profile, e.g. `on_battery = "quiet"`,
  `on_ac = "balanced"`, optional `on_ppd_profile` mapping PPD profiles to MSI profiles.
  Triggers come from power_supply udev rescan/telemetry changes (AC `online` with
  battery status fallback) and an owner-verified PPD D-Bus `PropertiesChanged` watcher.
  Precedence: a matching `on_ppd_profile` rule wins over AC/battery, and active
  auto-switch rules win over boot/resume restore. Manual apply overrides the current
  trigger's rule until the next trigger change unless `/etc/msi-center/config.toml`
  sets `[automation] manual_override = false` (then the next post-snapshot evaluation
  re-applies the rule even if the trigger is unchanged). Conflicts with TLP/PPD are
  documented; `doctor` reports when another power manager is active.
- **Boot restore:** the daemon serves D-Bus immediately and restores in a background
  task after a **bounded** 15 s wait for backing devices (power_supply, HID enumeration,
  msi-ec platform device), re-probing while waiting. If devices remain missing it
  enters a degraded status (`GetRestoreStatus`) and retries only pending modules on
  `DeviceChanged` (capped at 5 retries) without blocking. A missing device/profile is a
  warning/pending item, not a crash; explicit user applies clear a module from pending.
  Explicit API-set restore config in `state.json` overrides the `/etc` fallback;
  `ClearBootRestore` returns to it; `/etc` is never written by the daemon.
- **Suspend/resume:** logind `PrepareForSleep` signal is an event source; after resume
  the daemon re-probes devices off the event loop (HID node numbers may change),
  reopens HID handles on apply and re-applies restore state with last-applied persisted
  `daemon` settings taking precedence over the boot profile, then re-evaluates
  auto-switch rules.

## 7. Security and safety

- **Threat model:** local unprivileged users and compromised desktop apps may call
  system D-Bus. They must not be able to write arbitrary files, EC addresses, or HID
  payloads.
- Daemon inputs validated against module schemas; backends only touch pre-resolved,
  allowlisted sysfs attributes and HID devices opened by VID/PID from the board
  profile/built-in table. No shell invocation with request data; no path strings in
  D-Bus parameters.
- M4 writes are constrained by backend allowlists: `MsiEcBackend` only reads
  `MSI_EC_ATTRIBUTE_NAMES` and only writes `{shift_mode, fan_mode, cooler_boost,
  super_battery}` with non-empty, whitespace-free values; battery writes go through
  `write_charge_control_end_threshold` with a `fullmatch` battery-name check and integer
  0..100 bound; `HostSystem.write_text` rejects relative paths and `..`. No raw EC
  access is added.
- HID payload builder bounds color count/packet length. The Katana protocol uses
  64-byte feature reports with 10 header bytes, leaving room for at most **13 color
  keyframes**; more colors must be rejected, never silently truncated.
- M5 profile imports cap TOML at 64 KiB, require `schema_version = 1`, reject unknown
  top-level/profile fields and validate every module section against the runtime schema
  (experimental keys require `org.msicenter.experimental`) before storing. Referenced
  profiles in `SetAutoSwitch`/`SetBootRestore` are validated and checked for
  experimental keys too, so automated applies only reuse profiles/config previously
  authorized by the user through Polkit. No new raw sysfs/HID/path inputs are
  introduced.
- udev rule: use `TAG+="uaccess"` only (seat-local access). Never `MODE="0666"`.
  The daemon itself runs as root and does not rely on the rule. The package never
  deletes unowned files: `doctor` flags legacy artifacts
  (`/etc/udev/rules.d/99-msi-katana-rgb.rules` with `MODE=0666`, `/opt/msi-katana-rgb`)
  and an explicit root migration command (`msi-center migrate-katana-rgb`, with
  confirmation) removes them so old and new rules are never installed side by side.
- Experimental features (`ec_sys` fan curves) are disabled by default, require an
  explicit admin config flag (`[experimental] fan_curves = true`) + a verified board
  profile + Polkit `auth_admin_keep`, reject non-monotonic/out-of-range curves before
  any write, use bounded allowlisted EC offsets only, and never ship untested board
  offsets. On clean daemon shutdown, hooks best-effort revert the EC mode register to
  automatic fan control; documented residual risk remains that a crash/forced kill
  leaves the last written EC curve active until firmware/EC reset or reboot.
- `doctor` flags `ec_sys write_support=1` (e.g. enabled by `isw`) as high severity and
  reports competing writers per resource.
- Never ship or expose `msi-ec` `debug=1` EC read/write attributes. No BIOS/EC flashing.
- Never read or export DMI serial/UUID files. `Doctor()` output is always redacted to
  allowlisted fields/resources (`include_dump` does not bypass redaction).

## 8. Packaging for Arch Linux

- **Build:** `pyproject.toml` (PEP 621, setuptools or hatchling). Console scripts:
  `msi-center` (CLI), `msi-center-gui` (GUI), plus
  `python -m msi_center.daemon` used by the systemd unit (or a `msi-centered` script).
- **Runtime dependencies:** `python`, `python-hidapi` (lighting), `python-pyqt6`
  (GUI), `python-pyudev` (provides the `pyudev` module; udev monitoring; or netlink
  equivalent), a D-Bus library for
  daemon/CLI and logind signal monitoring (confirmed in M2; candidates: `dbus-fast`
  under asyncio, with PyQt6 `QtDBus` or shared client in GUI). Keep daemon/CLI free of
  PyQt6 so headless installs work.
- **Optional dependencies (AUR, not hard deps):** `msi-ec-dkms-git` for EC features;
  `ec_sys` with `write_support=1` only for experimental fan curves.
- **Arch package** `msi-center` (single binary package; ADR-009 decided: GUI and
  hidapi runtime dependencies included) installs:
  - Python package in system site-packages via `python -m installer` (wheel built with
    `python -m build --wheel --no-isolation`);
  - `/usr/lib/systemd/system/msi-centered.service` (enable via documented
    `systemctl enable --now`);
  - `/usr/share/dbus-1/system.d/org.msicenter.conf`;
  - `/usr/share/polkit-1/actions/org.msicenter.policy`;
  - `/usr/lib/udev/rules.d/70-msi-center.rules` (`uaccess` only);
  - `/usr/share/applications/msi-center.desktop` and
    `/usr/share/icons/hicolor/scalable/apps/msi-center.svg`;
  - `/etc/msi-center/config.toml` marked in `backup=(...)`;
  - docs/licenses under `/usr/share/doc/msi-center` and `/usr/share/licenses/msi-center`.
- **Repository:** `packaging/arch/PKGBUILD`, `.SRCINFO`, `msi-center.install` (with
  `post_install`/`post_upgrade` guidance; `source=` points to the deterministic GitHub
  release asset `msi-center-$pkgver.tar.gz` produced by
  `scripts/build-release-tarball.sh`, with the real sha256 pinned in `PKGBUILD`/
  `.SRCINFO`; AUR packaging is excluded from the source tarball to avoid a
  self-referential checksum, and the exact asset upload remains a maintainer step).
  `docs/USER_GUIDE.md`, `docs/RELEASE.md`, `CHANGELOG.md`,
  `docs/MSI_KATANA_RGB_MIGRATION.md`, issue templates and an Arch container CI job
  (ruff/mypy/pytest, desktop-file-validate, systemd-analyze verify, namcap, SRCINFO
  diff, wheel build) support the 1.0 release process.
- **Migration from `msi-katana-rgb`:** code and credits are folded into the Lighting
  module. The standalone repo gets a final release pointing to `msi-center`; a
  `msi-katana-rgb` compatibility launcher may open the Lighting page for a transition
  period. The `msi-center` pacman package never deletes files it does not own:
  `doctor` flags the old `/etc/udev/rules.d/99-msi-katana-rgb.rules` (`MODE=0666`),
  `/opt/msi-katana-rgb`, `/usr/local/bin/msi-katana-rgb` and the legacy desktop entry;
  an explicit root command `msi-center migrate-katana-rgb` (with confirmation) removes
  them. The final `msi-katana-rgb` release/uninstaller removes its own files for users
  migrating from that package.

## 9. Testing and quality

- **Test harness without hardware:** backends accept a configurable sysfs root
  (`MSI_CENTER_SYSFS_ROOT` for tests only / constructor injection) and a fake HID
  transport. `tests/fixtures/sysfs/` contains captured anonymized trees for several
  board/kernel combinations (msi-ec present, absent, rejected-firmware,
  `msi_wmi_platform` only, partially available).
- **Layers of tests:** unit tests for validators, schema, profile resolution, rule
  precedence; module tests against fake backends; daemon tests over a private session
  bus (`dbus-daemon` with `DBUS_SYSTEM_BUS_ADDRESS` override); HID protocol golden
  packet tests; suspend/resume and hotplug simulations; migration regression tests
  from `msi-katana-rgb`.
- **End-to-end daemon test:** validate the real systemd hardening options (sysfs write
  + `/dev/hidraw*` open through the unit) in M2 before relying on them.
- **Hardware smoke:** `msi-center doctor --dump` and manual checklist per module on
  the reference Katana; community reports for other boards via an issue template.
  M4 fake-sysfs coverage spans healthy, partial, unsupported-firmware (reference root),
  missing-module, loaded-without-device, missing-attributes, permission-denied,
  read-back mismatch, partial write failure and competing power-manager scenarios;
  hardware smoke testing on an msi-ec-supported board remains pending (M3.5).
  M5 tests cover profile schema/import-export/CLI/GUI, Lighting profile sections,
  cross-module partial failures, auto-switch trigger precedence/manual override/PPD
  watcher (late start/owner loss/new owner), daemon AC unplug/replug integration,
  bounded restore wait + degraded retry + precedence, pending-only capped retries,
  concurrent automation serialization, experimental gates on referenced profiles,
  resume hidraw renumbering, automation/restore CLI, active profile flag, and root-free
  `GetRestoreStatus` over a private bus. M6 tests cover config/board-profile fan_curve
  validation, bounded ec_sys byte backend, curve schema monotonicity/bounds, fan_thermal
  probe reasons/apply/read-back/shutdown revert/experimental Polkit gates and the fact
  that MS-1585 ships no fan_curve offsets, plus system_controls msi-ec/LED capabilities,
  partial/permission/read-back cases, curve CLI and GUI risk-notice editing. Audit 8
  regressions cover auto-first custom writes from custom mode, curve-mismatch vs
  mode-mismatch errors, failure reverts, retained shutdown handles across failed
  re-probes/read failures, firmware allowlists/exact board matching, EC-decoded state
  and unknown bytes, `min_top_fan`, safe auto-only apply authorization, contradictory
  Fn/Win validation, bundled-profile parsing and main shutdown hook wiring.
- **CI:** GitHub Actions on an Arch Linux container: `ruff`, `mypy`, `pytest`, build
  package with `makepkg` (or `namcap` where practical) and validate unit/desktop files.
- **Observability:** structured daemon logs (journald) with levels and no secrets;
  read-back verification where supported and explicit `write_ack`/`none` otherwise;
  errors surfaced to CLI/GUI with reason codes.

## 10. Architecture decisions

| ID | Decision | Status |
|---|---|---|
| ADR-001 | Python 3.11+ with PyQt6 GUI, reusing `msi-katana-rgb` code | Proposed |
| ADR-002 | Root system daemon as single intended writer; unprivileged D-Bus clients; per-resource conflict detection | Revised after audit |
| ADR-003 | Runtime probe is authority for capabilities; board profiles are metadata only; msi-ec reason codes include unsupported firmware and loaded module source | Revised after audit |
| ADR-004 | Schema used for validation and UI hints; hand-written CLI; fixed apply order (no policy solver) in 1.x | Revised after audit |
| ADR-005 | System bus + polkit; `allow_active=yes` for normal writes, `auth_admin_keep` for experimental | Proposed |
| ADR-006 | D-Bus transport: `dbus-fast` asyncio raw `Message` RPC with JSON payloads; shared async client in `clients/dbus_client.py` (no ProxyObject/introspection dependency) | Decided (M2) |
| ADR-007 | Static module registry (no third-party entry points in 1.x) | Proposed |
| ADR-008 | `/etc` admin-owned read-only defaults; daemon state/profiles/automation in `/var/lib`; GUI prefs per user | Revised after audit |
| ADR-009 | Single Arch package; GUI (PyQt6) and hidapi runtime dependencies included, msi-ec/PPD optional | Decided in M7 |
| ADR-010 | Verification per module: `read_back` where supported, `write_ack`/`none` for write-only HID (Lighting cache, unverified until written) | Added after audit |
| ADR-011 | Telemetry uses `msi_wmi_platform` hwmon plus `msi-ec` where present; units declared per backend | Added after audit |
| ADR-012 | GPU/MUX module, tray client, generated CLI, dependency solver deferred post-1.0 | Added after audit |
| ADR-013 | M4 Performance/Battery are read-back modules persisted as `daemon` settings; Super Battery vs. shift mode is a warning, not a solver; Dashboard is read-only with daemon-side polling (1 s) and throttled `ModuleStateChanged` signals | Added in M4 |
| ADR-014 | Generic schema-driven CLI (`module ...`) covers M4 write modules and simple GUI pages render schema settings; Dashboard has a custom read-only page | Added in M4 |
| ADR-015 | Profiles are schema-versioned TOML with daemon-side validation/semantic hooks and TOML import/export (`ImportProfile`/`ExportProfile`, 64 KiB cap); built-ins are empty placeholders with no-op warnings; automated applies reuse already-authorized stored profiles; manual override defaults on and is configurable in `/etc` admin config | Added in M5, revised after Audit 7 |
| ADR-016 | Boot restore precedence is persisted `daemon` settings < restore profile < explicit `boot_restore.modules`; resume lets last-applied persisted settings outrank the boot profile; boot restore runs as a bounded (15 s) background task with `GetRestoreStatus` degraded state, pending-only capped `DeviceChanged` retries, `ClearBootRestore`, and rule re-evaluation after restore | Added in M5, revised after Audit 7 |
| ADR-017 | Auto-switch trigger precedence is matching `on_ppd_profile` > AC/battery and active rules win over restore; power source uses AC `online` with battery status fallback; PPD is watched via owner-verified `PropertiesChanged` with late-owner recovery; one async operation lock serializes restore/automation/apply; udev/telemetry post-snapshot hooks evaluate rules | Added in M5, revised after Audit 7 |
| ADR-018 | `system_controls` exposes allowlisted msi-ec toggles and LED backlight capabilities dynamically with read-back verification, partial capability support, and Fn/Win opposite-side validation | Added in M6, revised after Audit 8 |
| ADR-019 | Experimental fan curves use exact-board, BIOS/EC-firmware-allowlisted verified ec_sys offsets only (no shipped MS-1585 offsets), admin config opt-in + `auth_admin_keep` (safe `mode=auto` uses `apply`), monotonic/bounded curve schema with `min_top_fan`, bounded byte backend with auto-first/verify/manual-last and failure/shutdown revert retained across failed re-probes, EC-decoded state (`curve_known`), prominent risk notice and full power-off reset guidance; upstream msi-ec remains preferred if it exposes fan curves | Added in M6, revised after Audit 8 |
| ADR-020 | M7 release prep: app/package 1.0.0 with separate daemon API v1 SemVer policy; PKGBUILD/.SRCINFO/install script, desktop/icon, user/release docs, changelog/migration notice, issue templates and Arch CI job; AUR upload/git tagging/hardware smoke remain explicit release checklist items | Added in M7 |
| ADR-021 | The GUI binds every view of a module to one `ModuleModel`; reversible settings are written on change and always show the read-back value, while Lighting, experimental and multi-part settings are staged behind Apply. Unknown modules still get a page from their schema. The window opens without the daemon and reconnects | GUI redesign, 1.1.0 |
| ADR-022 | The Dashboard shows cooling as a schematic drawn with QPainter: colour means temperature, movement means reported fan speed. It redraws only the fans, at 30 fps, and only while the window is visible and active. GUI-only preferences live in `QSettings`, never in the daemon | GUI redesign, 1.1.0 |
| ADR-023 | CPU load, memory and storage use are read by the GUI from `/proc` and `statvfs`, not added to the daemon: they need no privileges and no hardware access, so API v1 stays as it is | Unreleased |

## 11. Open questions

1. Whether to split the Arch package into `msi-center` + `msi-center-gui` in a future
   major release (ADR-009 currently ships one package with GUI/hidapi dependencies).
2. Localization scope for GUI/CLI (English first; Qt translations for Turkish later).
3. Priority/timeline for upstream `msi-ec` EC-firmware support on the reference
   Katana (required before M4/M5/M6 hardware testing on it). The D-Bus stack is
   settled by ADR-006 (`dbus-fast` raw messages + shared async client; the GUI uses
   `DaemonGuiBridge` rather than `QtDBus`).
