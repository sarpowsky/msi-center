# Audit log

## Audit 1 — Logical and architectural audit (Claude Opus 5.5)

- **Date:** 2026-12-20
- **Model:** Claude Opus 5.5 (`claudeAgent`, effort `high`)
- **Mode:** read-only audit of `README.md`, `docs/ARCHITECTURE.md`, `docs/ROADMAP.md`,
  cross-checked against the running reference machine (journal, modules, sysfs,
  `pacman -Qs`, `msi-katana-rgb` source).
- **Overall verdict:** overall shape sound and Arch-appropriate (root daemon as single
  writer, unprivileged D-Bus clients, polkit, runtime probing, module statuses). Main
  premise was wrong on the reference hardware: `msi-ec` rejects the EC firmware, raw EC
  write access is enabled system-wide via `isw`/`ec_sys`, and Lighting cannot support
  read-back. After corrections and trimming policy/schema-generation layers, M1–M3 are
  feasible now.

### Independent verification on the reference machine

After receiving the audit, the following were re-checked directly:

- `journalctl -k`: `msi_ec: Your firmware version is not supported!` (repeated at
  boot); `msi-ec` listed in `/etc/modules-load.d/msi-ec.conf` and `msi.conf`; no
  `/sys/devices/platform/msi-ec` device.
- `/etc/modprobe.d/isw-ec_sys.conf`: `options ec_sys write_support=1`; `ec_sys` loaded.
- `/dev/hidraw0`: `crw-rw-rw-+`, old `/etc/udev/rules.d/99-msi-katana-rgb.rules` exists
  alongside `99-msi-rgb.rules`.
- `/sys/class/hwmon/hwmon4`: `name = msi_wmi_platform` with `fan1_input`/`fan2_input`
  reporting working values.
- Installed: `isw 1.10`, `mcontrolcenter-bin 0.5.1`, `msi-ec-dkms-git r580`,
  `msi-perkeyrgb 2.1`, `openrgb 1.0rc2`, `power-profiles-daemon 0.30`.

### Findings and resolutions

| # | Severity | Finding | Resolution in revised docs |
|---|---|---|---|
| 1 | Blocker | Reference EC firmware unsupported by `msi-ec` (`Your firmware version is not supported!`); reboot quirk wrong; M4/M6 untestable on the only test machine | Fixed ARCH §2, §4.3, §4.4; removed reboot quirk; added reason code `msi_ec_unsupported_firmware` detected from kernel log; added Roadmap M3.5 upstream `msi-ec` firmware support prerequisite gating M4/M6 hardware testing, with alternate test-device option |
| 2 | High | Calling `msi-ec` "in-tree" misleading (in-tree subset vs. DKMS build overriding it) | README Goal, ARCH §1 now say "in-tree subset or DKMS build"; `doctor` reports loaded module file/version (in-tree vs. `updates/dkms`) |
| 3 | High | Read-back impossible for write-only Katana HID RGB protocol; real packet limit is 64 bytes − 10 header = 13 color keyframes | Added `verification: read_back \| write_ack \| none` to `ApplyResult` and principle 5; Lighting state = cached last write marked unverified / unknown after boot; packet limit and reject-oversize rule in ARCH §7, ROADMAP M3 (ADR-010) |
| 4 | High | Raw EC writes already enabled (`ec_sys write_support=1` via `isw`); `msi-perkeyrgb` mistakenly named a conflict for `1462:1601` | Per-resource conflict detection in ARCH §2, §3.1, §7; `ec_sys`/`isw` high-severity `doctor` finding; `isw` added to conflict lists; `msi-perkeyrgb` clarified as SteelSeries target, not a writer for this device; single writer described as best-effort |
| 5 | High | Telemetry backend missing (`msi_wmi_platform` hwmon works today); msi-ec fan speed treated as RPM though it may be a percentage | Added `msi_wmi_platform` hwmon backend as primary telemetry in README, ARCH §1/§4 diagram/§4.3/§9, ROADMAP M1/M4; units declared per backend/`SettingSpec`, no RPM claim for msi-ec fan speed (ADR-011) |
| 6 | Medium | Battery thresholds modelled as two independent settings; EC stores one end value, start is derived (end − 10) | ARCH §4.3 and ROADMAP M4 expose single `charge_limit` backed by `charge_control_end_threshold`; start threshold shown derived read-only |
| 7 | Medium | Config ownership contradiction: `SetAutoSwitch` would write `/etc` admin-owned backup file | Added `/var/lib/msi-center/automation.toml` daemon-owned in ARCH §5/§6 table, ADR-008, ROADMAP M2/M5; `/etc` is read-only admin defaults |
| 8 | Medium | Suggested systemd hardening (`PrivateDevices`, `ProtectKernelTunables`) would break `/dev/hidraw*` and sysfs writes | ARCH §5 lists explicit validated settings (no `ProtectKernelTunables=`/`PrivateDevices=`, `DeviceAllow=char-hidraw rw`, minimal `CapabilityBoundingSet`); ROADMAP M2 requires end-to-end unit test (exit criterion) |
| 9 | Medium | Suspend/resume not handled; hidraw number can change | Added logind `PrepareForSleep` event source in ARCH §4 diagram/§5/§6 and ROADMAP M2/M5; re-probe/reopen HID on resume/hotplug; resume restore behavior in M5 |
| 10 | Medium | Milestone dependency errors: Lighting profiles before profile store (M5); M2 stubbed `Apply`/polkit/signals needed by M3; Dashboard phase mismatch | M2 now delivers `Apply`, polkit, `ModuleStateChanged` end-to-end with trivial module; Lighting profile wiring moved to M5 (contract methods present from M2); README phase column corrected (M1 read-only status / M4 UI); M2 exit criteria updated |
| 11 | Medium | Root daemon could leak root-only DMI serial/UUID data via open read methods / `Doctor` | ARCH §4.3/§5/§7: never read `board_serial`/`product_serial`/`product_uuid`; `Doctor()` always redacted regardless of `include_dump`; read methods allowlisted only |
| 12 | Medium | Overengineering for current scope: dependency solver, generated CLI/GUI widgets, GPU module, tray | 1.x trims recorded in ARCH §1/§3.4/§4.2/§10 (ADR-004, ADR-012) and ROADMAP: fixed apply order, hand-written CLI, schema for validation/UI hints only, GPU module and tray deferred post-1.0 |
| 13 | Low | `AUDIT.md` referenced but missing; inconsistent status lines; old `MODE=0666` udev rule defeats daemon model | Created this `AUDIT.md`; aligned status lines; new udev rule is `uaccess` only; `doctor` flags legacy rule and explicit root migration command removes it (ARCH §7/§8, ROADMAP M3/M7, risks) |
| 14 | Low | Boot restore unbounded wait; missing udev-watch dependency | Bounded wait (e.g. 15 s) → degraded status + retries on `DeviceChanged` (ARCH §6, ROADMAP M5); `python-pyudev` (or netlink equivalent) added to dependencies (ARCH §8, ROADMAP M2) |

### Disposition

All 14 findings accepted and addressed in the revised documents.

## Audit 2 — Verification pass (Claude Opus 5.5)

- **Date:** 2026-12-20
- **Model:** Claude Opus 5.5 (`claudeAgent`, effort `high`)
- **Mode:** read-only verification of revised `README.md`, `docs/ARCHITECTURE.md`,
  `docs/ROADMAP.md`, `docs/AUDIT.md`.
- **Verdict:** all 14 findings are reflected in the three docs (not only marked resolved
  in `AUDIT.md`); revisions introduce no contradictions between docs. Five follow-up
  points and six minor nits remained; none was a blocker.

### Follow-up findings and resolutions

| # | Finding | Resolution |
|---|---|---|
| V1 | Unprivileged `doctor` cannot reliably read the kernel log (`dmesg`/`journalctl -k` restricted) | ARCH §4.3 / ROADMAP M1: root daemon reads the kernel journal and reports `msi_ec_unsupported_firmware`; direct unprivileged `doctor` infers it from module installed in `modules-load.d` + not loaded + no platform device; exit criterion allows either |
| V2 | Who removes old udev rule / `/opt` install; pacman should not delete unowned files; upgrade/uninstall wording unclear | Package never deletes unowned files; `doctor` flags legacy artifacts; explicit root command `msi-center migrate-katana-rgb` (with confirmation) removes old `99-msi-katana-rgb.rules`, `/opt/msi-katana-rgb`, legacy launcher/desktop entry; final old `msi-katana-rgb` release/uninstaller removes its own files (ARCH §7/§8, ROADMAP M3/M7, risks) |
| V3 | README Goal still lists `msi-perkeyrgb` and `MSIKLM` as tools to replace | Rephrased: per-key RGB tools are targeted only eventually, after 1.0 |
| V4 | No API path for boot profile; it lived only in admin-owned `/etc` yet M5 treats it as user-configured | Added `SetBootRestore` / `GetBootRestore` in API table; boot/resume restore profile stored in `/var/lib/msi-center/state.json`, `/etc/.../config.toml` is only an admin-owned fallback default and never written by daemon (ARCH §5/§6, ROADMAP M5) |
| V5 | ARCH and AUDIT promised a verification pass "recorded below" but none was present | Added this Audit 2 section; status lines aligned to "audits and a verification pass" |

### Minor nits and resolutions

- ROADMAP M2 exit criteria now explicitly require polkit allow **and** deny outcomes and
  observed `ModuleStateChanged` for the trivial module; trivial module documented as
  test-only, excluded from release builds (ARCH §5, ROADMAP M2).
- ARCH §8 / ROADMAP M2 dependency name fixed to Arch package `python-pyudev` (provides
  `pyudev` module).
- ROADMAP M3.5 safety warning added: only upstream-approved/merged configs for this EC
  firmware; never force an arbitrary "matching" firmware config (different EC memory
  maps could write wrong addresses).
- ARCH §4.3 / ROADMAP M4 corrected: start threshold is derived by the `msi-ec` driver
  (end − 10), not by the EC itself.
- README layout `core/` comment renamed from `policy` to `automation`.
- README `../msi-katana-rgb` relative link replaced with
  `https://github.com/sarpowsky/msi-katana-rgb` so it works on GitHub.

### Final disposition

All findings and nits from both Claude Opus 5.5 passes are addressed in the documents.
No blocking issue remains before starting M1. Concrete code, D-Bus signatures and
hardening unit settings should get a focused audit again when implemented (M1–M2).

## Audit 3 — M1 implementation audit (Antigravity Gemini 4 Neon)

- **Date:** 2026-12-20
- **Model:** Antigravity `gemini-4-neon`, thought level `high` (Claude Opus 5.5 code
  audit attempt was blocked by the provider's 5-hour rate limit; user approved checking
  with a good Antigravity model).
- **Mode:** read-only audit of the M1 code/tests plus running `pytest`, `ruff`, `mypy`
  and live `status`/`doctor` on the reference Katana.
- **Verdict:** clean, strictly read-only, privacy-respecting, no overengineering; no
  blockers, but three real-world Linux bugs and several medium gaps needed fixing
  before closing M1.

### Findings and resolutions

| # | Severity | Finding | Resolution |
|---|---|---|---|
| A1 | High | Peripheral `scope=Device` batteries (e.g. `apple_mfi_fastcharge_1-10`) polluted `power_supply` readings | `read_batteries` skips entries with `scope != "system"`; added fixture/unit test |
| A2 | High | `legacy.py` ignored comments and matched `"1462"`/`"0666"` anywhere in rules | Strip comments per line; match active vendor clauses (`ATTRS{idVendor}=="1462"` / `ID_VENDOR_ID=="1462"`) or katana filename; `MODE` checked on active lines only; regression tests for commented rule, idProduct-only 1462, SteelSeries rule |
| A3 | High | `hidraw_world_writable` flagged unrelated HID devices; only first matching interface considered | Scope finding to matched RGB controller(s) or MSI VID 1462 when no profile matches; `hid_controller_found` now reports all matching nodes (`details["nodes"]`) and per-node missing checks; tests for SteelSeries world-writable node and duplicate Katana interfaces |
| A4 | Medium | `HostSystem.path()` allowed `..`; `kernel_release` interpolated raw; `modinfo` executed under fake roots | Reject `..` path parts; validate kernel release and reject unsafe release in `find_module_file`; injectable `modinfo_runner`, default skips host binaries under fake root, prefers `/usr/bin/modinfo`; tests via runner and traversal |
| A5 | Medium | `ec_sys` modprobe parser missed `ec-sys` alias, ignored `/etc` shadowing/override precedence, did not report offending files | Normalize module names, shadow `/usr/lib/modprobe.d` by basename with `/etc`, last-value-wins lexical application, record `write_support_config_files`; doctor reports `configured_by`; tests for alias/precedence/source path |
| A6 | Medium | `status` text omitted `msi-ec` state/attributes | Render `msi-ec:` block with attributes (newlines flattened); healthy-root CLI test |
| A7 | Medium | `load_board_profile` allowed earlier product match to beat exact board match; weak validation (`products` string, vid/pid bounds) | Two-pass load: exact `board_name` matches first, product fallback after; validate `products` list and 16-bit vid/pid; tests |
| A8 | Medium | `hwmon` sorted sensors lexically (`temp10` before `temp1`); ordering test was a no-op | Numeric channel-index sort inside each chip; test with `temp2`/`temp10` and `fan2`/`fan10` |
| A9 | Medium | `find_module_file` layout too narrow (`updates`, `extra`, `extramodules`, `/usr/lib/modules`, underscore names) | Search `updates/dkms`, `updates`, `extra`, `extramodules`, `kernel/drivers/platform/x86` under `/lib/modules` then `/usr/lib/modules`, matching both hyphen/underscore names; tests |
| A10 | Low | Profile `suggested_conflicts` unused by doctor; M1 hint referenced missing migration command; tool probe missed `/usr/lib` and treated `tlp-stat` as TLP | Wire profile conflicts (fallback default) with `resource` labels in competing findings; M1-legacy hint says command arrives later/remove manually; add `/usr/lib`/`/usr/libexec` binary dirs; drop `tlp-stat` from TLP process names; tests |
| A11 | Low | CI did not verify wheel-bundled board profile; wording/dead helpers | CI builds wheel and asserts `msi_center/data/boards/MS-1585.toml` is packaged; CLI catches `MsiCenterError`; pyproject comment fixed; removed unused test helper/code |

### Disposition

All findings accepted and fixed with tests added first (red → green). Test suite grew
from 45 to 59 passing tests; ruff and mypy clean; live `doctor` no longer flags the
SteelSeries `99-msi-rgb.rules` rule as legacy MSI and `status` no longer lists the
peripheral MagSafe battery.

## Audit 4 — M1 fixes and M2 code audit (Antigravity Gemini 4 Neon)

- **Date:** 2026-12-21
- **Model:** Antigravity `gemini-4-neon`, thought level `high`.
- **Mode:** read-only audit of M1 fixes (Audit 3) and the new M2 daemon/D-Bus/polkit/
  stores/CLI/contrib/tests; ran `pytest`, `ruff`, `mypy`.
- **Verdict:** M1 fixes verified correct; M2 architecture clean and right-sized
  (raw `dbus-fast` JSON RPC, thin CLI, static registry, atomic stores), but not ready
  to close before fixing thread/async rescan races, D-Bus signal spoofing, polkit
  timeouts, experimental-action bypass, regex newline bypass, `apply_profile`
  semantics, JSON caps and systemd unit defects.

### Findings and resolutions

| # | Severity | Finding | Resolution |
|---|---|---|---|
| B1 | High | Unsynchronized concurrent rescans / async write races / TOCTOU on module availability | Added `RescanCoordinator` (single coalesced, tracked task; snapshot collection in worker thread, state mutation on loop; cancelled on shutdown; D-Bus `Rescan` routes through it), `threading.RLock` serialization in `DaemonService`, re-check module usability after authorization; tests for coordinator coalescing and post-auth disconnect |
| B2 | High | D-Bus signal spoofing in `LogindWatcher`/`DaemonClient`; overly broad bus policy | `LogindWatcher` resolves owner via `GetNameOwner`, tracks `NameOwnerChanged`, checks sender + path; `DaemonClient` tracks daemon owner and rejects non-owner signals; `org.msicenter.conf` scoped to `send_type="method_call" send_interface="org.msicenter.Daemon1"`; tests for spoofed signals, logind owner restart/forged sender |
| B3 | High | Polkit 5s timeout breaks interactive auth; client timeouts misreported; `AccessDenied` mapping | Polkit default 120s, unique `cancellation_id` + `CancelCheckAuthorization` on timeout/cancel, strict sender and bool-reply checks, real private-bus PolicyKit1 integration test; client mutating-call timeout 150s, distinct `DaemonTimeoutError`, `AccessDenied` → `NotAuthorizedError`; tests |
| B4 | High | Experimental-action bypass via `SetBootRestore` and stored profiles | `save_profile` and `set_boot_restore` now also require `org.msicenter.experimental` whenever experimental settings are present; `set_auto_switch`/`set_boot_restore` verify referenced profiles exist; allow/deny tests |
| B5 | High | Regex `$` trailing-newline bypass in profile names, TOML keys, config, kernel release | Switched validators to `.fullmatch()` (`stores.py`, `config.py`, `modules.py`); tests for trailing control chars, newline TOML keys round-trip, config/kernel release |
| B6 | High | Systemd unit defects (`char-null`, `Type=simple`, caps/journal) and unmet hardening verification wording | Unit is now `Type=dbus`/`BusName=org.msicenter.Daemon`, removed `char-null`, `SupplementaryGroups=systemd-journal`, `CapabilityBoundingSet=CAP_SYS_PTRACE`; static tests + `systemd-analyze verify` test; README no longer claims end-to-end validation. **Residual:** real root-level systemd unit test (sysfs write + hidraw open through unit) still pending before release |
| B7 | High | `apply_profile` aborts on unavailable modules, skips `on_profile()`, drops partial-failure state | Skips unknown/unavailable modules with warnings, calls `module.on_profile()`, persists and signals whenever `result.applied` is non-empty even with errors, returns top-level `errors`, and does not switch `active_profile` on total failure; tests |
| B8 | Medium | Unbounded JSON payloads, `NaN`/`Infinity`, unvalidated list values | 64 KiB JSON cap, rejecting `parse_constant`, recursion-error handling, `allow_nan=False` replies; schema rejects non-finite durations and non-scalar/>256-item lists; tests |
| B9 | Medium | Daemon misses bus disconnect, startup handler race, unwired logind plumbing | Handler registered before `request_name`; daemon waits on `stop_event` vs `bus.wait_for_disconnect()` and exits 1 on disconnect; logind callback invokes `handle_prepare_for_sleep(True)` / coalesced resume rescan; all daemon runtime tests pass |
| B10 | Medium | `pyudev` missing from runtime deps; unfiltered netlink monitor | Moved `pyudev>=0.24` to runtime dependencies; default monitor filters watched subsystems via `filter_by()` |
| B11 | Medium | Store consistency/resilience and unthrottled `Rescan()` | Transactional `StateStore` writes (state committed only after successful save), malformed custom profiles skipped by `list_profiles()`, `AutomationStore.load()` validated, coordinator min-interval/coalescing; tests |
| B12 | Medium | Test bug (`kind="sql"` duplicate test) and coverage gaps | Split duplicate-key vs invalid-kind tests; added private-bus polkit integration, spoofed signal, wire error/limits, client timeout/AccessDenied, SIGTERM/lock release, second-instance lock failure, partial-apply on_profile tests |
| B13 | Low | Custom conflict tools not probed; volatile sensor values trigger noisy `DeviceChanged`; config unknown keys ignored | Snapshot tool probe merges profile conflicts; `snapshot_changed()` compares structural fields only (ignores temps/fans/battery %); `load_config` rejects unknown sections/keys; tests |

### Disposition

All findings fixed test-first except the explicitly noted residual: a real root-level
systemd end-to-end unit test (writing msi-ec sysfs and opening `/dev/hidraw*` through
`msi-centered.service`) could not be run in the unprivileged development environment.
`systemd-analyze verify` passes and static hardening tests cover the unit; run the real
unit test on a supported machine/CI runner with systemd before release/M3 hardware
writes. Test suite grew from 115 to 144 passing tests; ruff and mypy clean (38 source
files).

## Audit 5 — M3 Lighting module, CLI, GUI audit (Antigravity Gemini 4 Neon)

- **Date:** 2026-12-21
- **Model:** Antigravity `gemini-4-neon`, thought level `high`.
- **Mode:** read-only audit of M3 files (Lighting protocol/driver/module/UI, CLI,
  migration, GUI bridge/app, schema, pyproject, tests) compared against the legacy
  `msi-katana-rgb`; ran `pytest` (208 pass), `ruff`, `mypy`.
- **Verdict:** clean architecture and solid foundations (packet parity, 13-keyframe
  cap, daemon/CLI free of PyQt6, no test backdoors), but six high issues needed fixing
  before closing M3: missing HID read handshake, GUI teardown/cross-thread signal
  crash, migration symlink/udev gaps, schema bounds, probe/hidapi checks, and GUI
  unavailable/Polkit/signal handling.

### Findings and resolutions

| # | Severity | Finding | Resolution |
|---|---|---|---|
| C1 | High | Missing post-write `get_feature_report` handshake (legacy parity regression) | `HidApiTransport.send_feature_report` now performs best-effort `get_feature_report(REPORT_ID_READ, PACKET_SIZE)` after every successful send; negative send results raise before reading; driver tests with fake hid module |
| C2 | High | GUI cross-thread signal use-after-free and uncancelled bridge tasks on shutdown | `LightingPage` tracks `_alive`/`destroyed`, guards future callbacks and `_safe_emit` against deleted Qt objects; `DaemonGuiBridge` cancels pending futures + runs `_shutdown` (cancel/gather tasks, close client) before stopping/closing loop; deferred/cross-thread/deleted-page and bridge close-cancel tests |
| C3 | High | Migration missed dangling symlinks and left `/dev/hidraw*` at 0666 | `legacy_artifacts` checks `is_symlink`; symlinks (including symlink-to-dir) are unlinked without touching targets; `reload_udev_rules` runs `udevadm control --reload-rules` + `udevadm trigger --subsystem-match=hidraw` on real root and reports warnings; tests for dangling symlink, symlink-to-dir safety, unallowlisted paths, EOF abort, udev runner |
| C4 | High | `probe()` missed `hidapi` check, duplicate hidraw interfaces, disconnect state reset | Default transport checks `importlib.util.find_spec("hid")` → `dependency_missing:hidapi`; any matching interface with existing node makes module available; `_known` resets on unavailable probe and on partial write failure after ≥1 packet; tests |
| C5 | High | Schema omitted Lighting bounds (invalid profiles/boot-restore, pre-auth rejection) | `SettingSpec` gained `min_items`/`max_items` and float `min_value`/`max_value` for `duration`; `color_list` enforces bounds; Lighting schema `colors` 1..13, `speed` 0.1..60.0; invalid profile/boot-restore rejected before Polkit; tests |
| C6 | High | GUI ignored unavailable modules, lacked Polkit retry/cancel, never listened to signals | `MainWindow` disables Lighting page and shows status/reason when module unavailable; Polkit `NotAuthorizedError` shows Retry/Cancel box; bridge subscribes to daemon signals (`add_signal_handler`) and `BridgeLightingController` refreshes state/availability on `ModuleStateChanged`/`DeviceChanged`; UI and bridge tests |
| C7 | Medium | CLI `--preset` left LEDs off after `off` or failed after partial-zone steady | Presets now include `effect: steady`; `rainbow` includes `zone_mask: 15` (explicit args still override); tests for preset after off and after partial-zone steady |
| C8 | Medium | Lighting settings persist class defaulted to `daemon`, writing temporary applies to `state.json` | All Lighting specs use `persist="hardware_flash"`; temporary applies stay only in module's in-memory unverified cache; service integration test verifies no `state.json` write |
| C9 | Medium | Stale doctor message claimed migration command not implemented | `legacy_udev_rule` and `legacy_install` messages now reference `sudo msi-center migrate-katana-rgb`; test assertion |
| C10 | Medium | Synchronous HID I/O blocked daemon event loop | `DaemonService.apply` runs module apply + recording in `asyncio.to_thread` under the service lock; test asserts apply executes off caller thread |
| C11 | Medium | `msi-center-gui` crashed without PyQt6; missing legacy credits | PyQt6 imports moved lazily after argument parsing; `--version` works without PyQt6 and missing dependency prints install hint; About dialog credits `natanalt`/MIT; entry-point subprocess and About tests |
| C12 | Medium | TDD/coverage gaps (driver untested, schema color_list, async GUI, bridge teardown, migration symlinks) | Added dedicated driver/schema/migration/UI/bridge tests covering handshake, custom factory errors, deferred futures, background-thread delivery, deleted page, signal refresh, close cancellation, symlinks, allowlist and udev reload |

### Disposition

All M3 findings fixed test-first. Residual hardware items remain: physical Katana smoke
test (real HID writes/flash save) and root-level systemd unit test have not been run
in this environment. Test suite grew from 208 to 232 passing tests; ruff and mypy clean
(49 source files).

## Audit 6 — M4 Performance, Battery, Dashboard audit (Antigravity Gemini 4 Neon)

- **Date:** 2026-12-21
- **Model:** Antigravity `gemini-4-neon`, thought level `high`.
- **Mode:** read-only logical/architectural audit of M4 backends/modules/service/
  telemetry/CLI/GUI/tests/docs; ran `pytest` (290 pass), `ruff`, `mypy` (58 files) and
  inspected new/changed files against the roadmap and safety rules.
- **Verdict:** strong design, clean boundaries, Polkit/allowlist/redaction intact, honest
  fake-sysfs vs hardware wording, no security blockers — but not ready to close M4:
  five High findings (per-tick heavy telemetry scans, GUI hiding ApplyResult errors,
  CLI exit-0/wrong unavailable error, probe permission/missing-attr edge cases, and
  snapshot/state/event-loop/staleness gaps) plus Medium/Low fixes were required.

### Findings and resolutions

| # | Severity | Finding | Resolution |
|---|---|---|---|
| D1 | High | `TelemetryPoller` called full `collect_snapshot()` every 1 s (spawned `modinfo`, scanned `/proc`/udev/static files per tick on real hosts) | Added `core.snapshot.collect_telemetry()` + `backends.msi_ec.probe_msi_ec_telemetry()` refreshing only hwmon/power_supply/msi-ec telemetry while keeping static probe fields; service uses `collect_telemetry_data()`; regression test forbids static probes/modinfo on telemetry ticks |
| D2 | High | GUI discarded `ApplyResult.errors`/warnings and claimed "read-back verified" on partial/mismatch failures; warnings/battery info hidden in settings page | `DaemonGuiBridge.apply_with_result()` + `BridgeModuleController.apply()` return `{result,state}` (Lighting adapter keeps plain state); `SimpleSettingsPage` surfaces errors as failure (never verified claim), displays apply/state warnings and battery summary; tests cover mismatch/partial/warnings and bridge combined result |
| D3 | High | `msi-center module set` exited 0 on `ApplyResult.errors`, wrote errors to stdout, and unavailable modules looked like "unknown setting" | `module_cli` checks `list_modules()` before schema/patch, raises `UnavailableError` with real reason, rejects modules with no configurable settings, prints errors to stderr and exits 1 (text and `--json`), never claims success; CLI tests for errors/unavailable/empty schema |
| D4 | High | Performance exposed mode enums without verifying current attr readable and missed `permission_denied` when unrelated attrs (e.g. `fw_version`) readable; Battery treated unreadable threshold as available and stopped at first battery; no permission_denied | Performance requires `key in ec.attributes` and checks relevant-attr presence for `permission_denied`; Battery checks threshold readability, reports `permission_denied` for unreadable threshold/super_battery, continues to later batteries; tests for all edge cases |
| D5 | High | Staleness/race/event-loop issues: Battery cached summary without `update_snapshot` (and dropped battery on unavailable); `_record_apply` left snapshot/Dashboard stale and mutable settings triggered spurious `DeviceChanged`; SystemModule never recomputed degraded->available on `update_snapshot`; poller could overwrite newer rescan snapshot; `apply_telemetry`/`apply_profile` blocked event loop; schema/pre-auth reads raced | Battery `update_snapshot` + unavailable summary; `_sync_telemetry_state_locked` refreshes snapshot/Dashboard inside `_record_apply` and excludes mutable setting values from `_structural_key`; SystemModule `_evaluate` on update + service status sync; snapshot generation guard discards stale polls; poller runs collect/apply in `to_thread`; `apply_profile` module I/O in `to_thread`; `get_schema`/pre-auth apply snapshot/schema under lock; tests for recovery/refresh/stale/generation/off-loop threads |
| D6 | Medium | GUI gaps: no schema refresh/rebuild when unavailable module becomes available; `degraded` Dashboard disabled; retry ignored unavailability and stale status stayed; Dashboard printed `None%`/`None` battery fields | Bridge fetches schema on `DeviceChanged` and emits schema callbacks (deduped); SimpleSettingsPage rebuilds form/loads state; window/bridge treat only `unavailable` as disabled (degraded refreshable); retry guarded + hides Polkit box on unavailable + status resets to Ready; missing values formatted `n/a`; tests for rebuild/degraded/retry/None |
| D7 | Medium | Battery start threshold derived unconditionally while dead-reading sysfs start and snapshot/status reported raw start (inconsistent after writes) | Removed dead start read/helpers; `power_supply` derives `charge_start` via shared `derived_charge_start(end)` (0-clamped end-10) for status/Dashboard/Battery module consistently; backend consistency test |
| D8 | Medium | `HostSystem.write_text` used `O_CREAT` (could create missing fake attributes, masking real sysfs failures); MsiEcBackend allowed non-printable control chars | `HostSystem.write_text` opens existing file with `O_WRONLY|O_TRUNC` (no create); `MsiEcBackend.write_attribute` requires printable/whitespace-free value; tests for missing attr/threshold not created and control-char rejection |
| D9 | Low | Settings page submitted all fields (could write unchanged/None defaults), duplicate retry path/bool check; CLI duration accepted nan/inf; stale ARCHITECTURE open question; Dashboard lacked explicit secret-redaction assertion; HANDOFF pre-M4 | Dirty-field tracking + changed-only patch + None guard + unified `_submit`; `_parse_duration` finite check; docs open questions cleaned / README+ARCHITECTURE+HANDOFF updated; Dashboard redaction test (`TOPSECRET`/`HID_UNIQ` absent) |

### Disposition

All M4 audit findings fixed test-first (red → green). Test suite grew from 290 to 319
passing tests; `ruff check src tests` clean; `mypy` clean (58 source files). Residual
hardware items remain unchanged and are documented honestly: M4 Performance/Battery real
EC write/read-back and mode-interaction smoke test require M3.5 upstream `msi-ec` support
for the reference Katana (`MS-1585`) or another supported test board; physical Katana
Lighting HID/flash smoke test and root-level `systemd` unit hardening test remain pending.

## Audit 7 — M5 Profiles & Automation audit (Claude Opus 5.5)

- **Date:** 2026-12-21
- **Model:** Claude Opus 5.5 (`claudeAgent`, effort `high`).
- **Mode:** read-only logical/architectural audit of M5 code/tests/docs (profiles/TOML
  import-export, CLI/GUI, Lighting profile section, auto-switch/PPD/power source,
  boot/resume restore, service/daemon wiring, safety/polkit rules); ran `pytest`
  (355 pass pre-fix), `ruff check src tests`, `mypy` (60 source files), and confirmed two
  High issues with scratch reproducers outside the repo.
- **Verdict:** not ready to close M5 before fixing two High problems (experimental
  authorization bypass through referenced profiles in `SetBootRestore`/`SetAutoSwitch`;
  restore and auto-switch overriding each other at boot/resume) plus Medium restore
  retry/serialization/no-op/built-in/active-profile/PPD-watcher findings and Low CLI/GUI/
  validation/docs issues. Clean areas verified: no serial/UUID/`HID_UNIQ` reads, daemon
  never writes `/etc`, profile name/import/schema/Polkit validation, D-Bus JSON/signature
  caps, signal sender verification, no test backdoors, Lighting reopens HID transport
  per apply, post-snapshot hooks only on structural changes.

### Findings and resolutions

| # | Severity | Finding | Resolution |
|---|---|---|---|
| E1 | High | Experimental-permission bypass: `SetBootRestore` only checked explicit modules (not referenced profile) and `SetAutoSwitch` only required `apply`; restore/auto-switch later applied referenced profiles without authorization | Both methods now load every referenced profile, validate its module sections against current schemas/semantic hooks, and require `org.msicenter.experimental` when any referenced profile has experimental settings; allow/deny tests for both |
| E2 | High | Restore and auto-switch overrode each other: boot/resume restore could overwrite the active auto rule and `evaluate_automation` reported `already_applied`; resume boot profile could undo last-applied state | Added one per-event-loop async operation lock serializing apply/apply_profile/evaluate/restore/process/set/clear; any restore that applied something resets automation tracking; boot restore then evaluates rules atomically (`evaluate=True` from main) so auto-switch wins; resume plan lets persisted last-applied daemon settings outrank the boot profile and re-evaluates rules; tests for boot/resume precedence and daemon startup |
| E3 | Medium-High | Pending restore retry re-applied the whole plan on every structural change without a cap, overwriting later user changes and retrying forever | Retry only modules still in `pending`; cap retries at `MAX_RESTORE_RETRIES = 5` with `retries` in status; explicit user `Apply`/`ApplyProfile` clears that module from pending; tests for preserved manual apply, explicit apply clearing, and cap |
| E4 | Medium | Concurrent `evaluate_automation` calls could double-apply or end on a stale rule because state was checked before `await` | Same async operation lock now wraps the full evaluate/restore/apply flow; re-checks trigger under lock; concurrent `gather` test asserts one trigger/AutoSwitchTriggered |
| E5 | Medium | Auto-switch counted an all-skipped apply as done (no errors) and switched/emitted `ActiveProfileChanged` with nothing applied | `_execute_profile_plan` switches active profile only when at least one result succeeded without errors; automation success requires actual applied results when the profile declared sections; all-skipped retries when modules return and test verifies no active switch until applied |
| E6 | Medium | Built-in `balanced`/`quiet`/`max` profiles are empty but were reported as applied and became active | Documented them as empty placeholders; applying a profile with no applicable settings adds a warning, does not switch active profile, and CLI/GUI report "No settings applied"; tests cover warning/no active/no signal |
| E7 | Medium | Active profile was stored/signaled but not readable through any API, CLI or GUI | `ListProfiles`/`GetProfile` payloads now include `active`; CLI `profile list` marks `(active)`; GUI profiles list/detail shows active marker/line; deleting the active profile clears `active_profile`; tests |
| E8 | Medium | PPD watcher failed permanently if PPD wasn't on the bus at startup, kept a stale PPD profile after owner loss, and didn't re-read `ActiveProfile` on a new owner | Watcher now always subscribes to `NameOwnerChanged` + `PropertiesChanged`, returns `None` initially when absent, clears PPD via `None` callback on owner loss, and queries `ActiveProfile` when a new owner appears (scheduled on the running loop); main accepts `None`; unit orders after `power-profiles-daemon.service`; tests for late start/owner loss/refresh |
| E9 | Low-Medium | Restore wait/resume and rescan coordinator applied snapshots (probes) on the daemon event loop, risking D-Bus/Polkit stalls while a worker held the service lock | `apply_snapshot` now runs through `asyncio.to_thread` in restore wait/resume and `RescanCoordinator`; thread-run test for coordinator snapshot collection/apply |
| E10 | Low-Medium | No CLI for auto-switch, boot restore or restore status; no way to clear API-set boot restore back to `/etc` fallback | Added `msi-center automation show|set` (patch semantics, `--clear`) and `restore show|set|clear|status`; new `ClearBootRestore` service/D-Bus/client/bridge/GUI button; CLI/roundtrip tests |
| E11 | Low | CLI partial apply said "Apply failed" despite applied modules; `profile export --output` overwrote silently; GUI dropped refresh while busy/imported oversized files without local check/claimed empty profiles applied; deleting referenced profiles silently broke rules | Partial apply prints "Applied with errors"; export requires `--force` to overwrite; GUI coalesces pending refresh after busy, checks 64 KiB import cap, reports "No settings applied"; delete refinement: service refuses deleting profiles referenced by automation/boot restore; tests |
| E12 | Low | Profile validation rejected whole profiles for one stale invalid module; Lighting steady colour/zone mismatch wasn't caught at save | `_build_profile_plan` skips invalid stale modules with a warning; optional module `validate_settings` semantic hook added (Lighting steady colour/zone count) and invoked by profile/boot-restore validation; tests |
| E13 | Low | Docs out of date/inaccurate: HANDOFF still M1–M4/319 tests, ARCH claimed state.json holds cached Lighting writes, resume/manual-override behavior descriptions stale | Rewrote HANDOFF for M1–M5, removed Lighting state.json claim, updated README/ARCHITECTURE for auto-switch-wins precedence, resume persisted-first restore, capped pending-only retries, `manual_override=false` behavior, 61 files/372 tests |

### Disposition

All Audit 7 findings were fixed test-first (red → green). Automated work is serialized
with an async operation lock, experimental gates cover referenced profiles, restore
retries are pending-only/capped and never overwrite later manual applies, auto-switch
rules win over boot/resume restore, and the active profile/PPD lifecycle is observable
through CLI/GUI and robust to PPD owner changes. Test suite grew from 355 to 372 passing
tests; `ruff check src tests` clean; `mypy` clean (61 source files). Residual hardware
items are unchanged: M4 Performance/Battery real EC writes need M3.5 upstream `msi-ec`
support for `MS-1585` (or another supported board); physical Katana Lighting HID/flash
smoke test and root-level `systemd` unit end-to-end test remain pending.

## Audit 8 — M6 Advanced controls audit (Claude Opus 5.5)

- **Date:** 2026-12-21
- **Model:** Claude Opus 5.5 (`claudeAgent`, effort `high`).
- **Mode:** read-only logical/architectural audit of M6 (experimental board-profiled
  `ec_sys` fan curves, `system_controls`, board-profile model/workflow, schema/CLI/GUI/
  docs); ran `pytest` (408 pass pre-fix), `ruff check src tests`, `mypy` (65 source
  files), and confirmed fan-curve write/revert/state/profile findings with a scratch
  fake-EC reproducer outside the repo.
- **Verdict:** not ready to close M6 before fixing two High issues in the fan-curve
  write/revert paths (unsafe custom write ordering and lost shutdown revert handle after
  failed re-probe) plus Medium/Low findings on fan-curve board/firmware matching, state
  read-back honesty, safety/reset docs, reference-fixture LED accuracy, curve/profile
  validation, Fn/Win validation, usability and test gaps. Clean areas verified: privacy
  (no serial/UUID/HID_UNIQ reads), validate-before-auth across mutating paths,
  experimental Polkit gates across apply/profile/import/boot restore/auto-switch, config
  off-by-default gate, bounded allowlisted EC backend (0..255, <=256 bytes, no create),
  no raw EC access over D-Bus, no test backdoors, `doctor` keeps flagging
  `ec_sys_write_support` high, no fan-curve offsets shipped for MS-1585.

### Findings and resolutions

| # | Severity | Finding | Resolution |
|---|---|---|---|
| F1 | High | Failed/mismatched custom fan-curve apply could leave EC in manual mode with partial/unknown curve; write order wrote curve while already manual; curve mismatch was mislabeled as mode mismatch | Custom apply now switches to auto and verifies first, writes padded curve bytes and verifies exact read-back, then writes/verifies manual mode last; any error/mismatch reverts to auto again (reported in warnings/errors, failed revert kept as error) and curve mismatches have a distinct `fan_curve: read-back mismatch` message; tests for failures/mismatches starting from custom mode |
| F2 | High | Shutdown revert handle disappeared when a re-probe found the module unavailable (backend/profile cleared), so `on_shutdown` returned `None` while EC remained manual | Separate `_revert_handle` (backend+profile) retained once manual apply occurs and cleared only after verified auto; probe dropping to unavailable best-effort reverts before clearing the module while keeping the handle on failure; `on_shutdown` uses the handle even if reads fail; tests for failed re-probe + shutdown and read-back failure at shutdown |
| F3 | Medium | Fan-curve profile matched by product-name fallback, and no BIOS/EC-firmware allowlist was checked at probe | Product fallback now strips `fan_curve` (exact `board_name` required); loader requires non-empty `bios_versions` and/or `ec_fw_versions`; probe reports new `fan_curve_firmware_mismatch`; tests + README/ARCH examples updated |
| F4 | Medium | `fan_thermal.get_state` returned cached mode/curve labelled `read_back`; unexpected EC bytes/curves were reported as old values | State now reads EC mode byte and decodes the padded curve from EC bytes (`curve_known`), reports `mode: null`/`curve_known: False` for unknown/corrupt bytes, never labels stale cache as read-back; tests for decoded custom state, unknown byte and corrupt curve |
| F5 | Medium | Safety/reset guide claimed SIGHUP reloads config and reboot always resets; session-only settings could re-apply via boot restore/auto-switch profiles | Docs/RISK_NOTICE now say config changes require daemon **restart** (SIGHUP only rescans), remove `fan_thermal` from boot-restore/auto-switch profiles because those paths can re-apply it, and use full power-off/EC reset (warm reboot may not clear EC RAM) |
| F6 | Medium | Reference fixture claimed `msiacpi::kbd_backlight` on the Katana, but that LED is registered by msi-ec and is absent while msi-ec rejects firmware | Removed LED from reference fixture; LED partial-capability test moved to a synthetic LED-only root; `system_controls` now honestly reports unavailable (`msi_ec_unsupported_firmware`) on reference without msi-ec/LED; docs corrected |
| F7 | Low | Curve safety/layout: all-zero curve allowed; fan byte unit and fixed interleaved/padded layout undocumented | Board profile adds `min_top_fan` (0..100, default 70) validated by module/profile settings; all-zero/top-fan-too-low curves rejected; README/ARCH document interleaved padded layout, 0-100 percent assumption and need to extend model for different EC tables |
| F8 | Low | `fn_key`/`win_key` contradictory same-side settings accepted then failed read-back | `SystemControlsModule.validate_settings` and effective-pair apply check reject equal `fn_key`/`win_key` before writes/auth; tests for direct apply, profile save, service pre-auth rejection |
| F9 | Low | Stale HANDOFF/ROADMAP/AUDIT status docs | Updated HANDOFF, ROADMAP, README, ARCHITECTURE and added this Audit 8 section; counts 424 tests / 65 source files |
| F10 | Low | `max_points = 1` accepted (schema min 2), mode register could overlap curve bytes, no test parsing all bundled profiles | Loader requires `max_points` 2..8, rejects mode/curve register overlap, and defensively reports `fan_curve_profile_invalid` for <2; added test parsing all bundled board profiles |
| F11 | Low | Reverting to safe `mode=auto` required `org.msicenter.experimental`; CLI schema didn't mark experimental risk; `--save` printed save=True for session-only modules | Added optional module `requires_experimental` hook: `fan_thermal` `{"mode":"auto"}` uses normal `org.msicenter.apply` while custom/curve/profile references remain experimental-gated; CLI schema prints `risk: experimental`; module CLI only passes/reports `save` for modules exposing `hardware_flash` settings; tests |
| F12 | Low | Test gaps: custom-start failure/mismatch/revert, curve vs mode mismatch, re-probe shutdown, read failure shutdown, daemon main shutdown wiring | Added regression tests covering all; `test_daemon_main_calls_service_shutdown_in_finally` checks daemon cleanup invokes `service.shutdown()` |

### Disposition

All Audit 8 findings were fixed test-first. Fan-curve writes are now auto-first,
verified and safely reverted; revert handles survive failed re-probes; fan-curve profiles
require exact board match + firmware allowlists + `min_top_fan`; state honestly decodes
EC values; system controls validate Fn/Win consistency; reference hardware/fixture and
reset docs are accurate; safe `mode=auto` revert only needs normal apply authorization.
Test suite grew from 408 to 424 passing tests; `ruff check src tests` clean; `mypy` clean
(65 source files). Residual hardware items remain unchanged and honestly documented:
M3.5 upstream `msi-ec` support for reference `MS-1585` (or alternate supported board) is
still pending for M4/M5/M6 hardware smoke tests, physical Katana Lighting HID/flash test
and root-level systemd unit test remain pending (M6 smoke should also verify hardened
unit debugfs `/sys/kernel/debug/ec/ec0/io` access); no untested fan-curve offsets are
shipped.


## Audit 9 — M7 Packaging, docs and 1.0 release preparation audit (Claude Opus 5.5)

- **Date:** 2026-12-21
- **Model:** Claude Opus 5.5 (`claudeAgent`, effort `high`).
- **Mode:** read-only audit of M7 artifacts (PKGBUILD/.SRCINFO/install script, desktop/
  icon, systemd/polkit/D-Bus/udev assets, user/release docs, changelog, migration
  notice, issue templates, CI workflow, versions/tests); ran `pytest` (431 pass
  pre-fix), `ruff`, `mypy` (65 files), `makepkg --printsrcinfo` diff, `bash -n`,
  `desktop-file-validate`, `systemd-analyze verify`, XML/TOML/YAML checks and Arch
  package-name checks.
- **Verdict:** versions and pending-release claims were truthful and consistent, but
  two High CI defects meant the Arch packaging job had never run successfully; plus
  Medium/Low packaging, udev, docs, metadata and test-coverage issues needed fixing
  before sign-off.
- **Clean areas verified:** version 1.0.0/API v1 consistent across app/pyproject/
  PKGBUILD/.SRCINFO/changelog/docs/tests; PKGBUILD follows Arch Python build/install
  guidelines with standard paths/backup and no sudo/systemctl execution; D-Bus/polkit
  XML and icon valid; privacy allowlists/redaction and issue-template warnings correct;
  release residuals (hardware smoke, AUR upload, tag/checksum, clean install/uninstall)
  honestly listed as pending.

### Findings and resolutions

| # | Severity | Finding | Resolution |
|---|---|---|---|
| G1 | High | Arch CI job installed nonexistent `python-mypy`, so the job failed before lint/tests/namcap/SRCINFO ran ("Arch CI validation" unverified) | Replaced with Arch `mypy`; added regression test forbidding `python-mypy` and checking required Arch packages/tools in the job |
| G2 | High | Arch CI ran pytest as root, and the SRCINFO test invokes `makepkg` which refuses EUID 0; later `.SRCINFO` step created the builder user too late | CI now creates/chowns a non-root `builder` user first and runs lint/mypy/pytest/packaging/SRCINFO/wheel steps as `builder`; the makepkg test skips when root; tests assert builder setup precedes tests |
| G3 | Medium | udev rule named `99-msi-center.rules` ran after systemd `73-seat-late.rules`, so `uaccess` ACL never applied | Renamed rule to `70-msi-center.rules` across contrib, legacy scanner `_NEW_RULE_NAME`, PKGBUILD, docs/tests; added test asserting number <73, active lines uaccess-only, legacy scanner ignores new rule |
| G4 | Medium | PKGBUILD `depends` omitted `polkit` (required for every write) and hicolor icon theme/dbus | Added `polkit`, `dbus`, `hicolor-icon-theme`; tests verify runtime dependency coverage |
| G5 | Medium | PKGBUILD had no `check()` despite Arch Python guidelines recommending tests | Added `checkdepends=('python-pytest' 'dbus')` and `check()` running hardware-free tests with `QT_QPA_PLATFORM=offscreen`/`PYTHONPATH`; removed unnecessary `python-wheel` makedepend; `.SRCINFO` regenerated; tests |
| G6 | Medium | "namcap clean" (M7 requirement) was unverified locally with no evidence CI had run; CI Arch job never reached namcap | Fixed CI chain so namcap PKGBUILD runs as builder; kept namcap package/CI green run explicitly listed as pending residual in RELEASE/README/CHANGELOG/HANDOFF (not claimed done) |
| G7 | Medium | USER_GUIDE presented AUR install as already available and "build from repository" failed without tagged tarball | Reworded AUR section as post-publication, added local-tarball/source-override `makepkg` recipe and source dev path; docs truthful |
| G8 | Low | `.install` `pre_remove` claimed to stop daemon but printed only; no restart hint on upgrade | `.install` now prints exact `sudo systemctl disable --now msi-centered` before removal and `sudo systemctl try-restart msi-centered` after upgrade (no actual systemctl in package scripts); tests |
| G9 | Low | Bug template referenced `status --json` for API version, but status payload lacked `api_version` | Added `api_version` to `DaemonService.get_status()` payload, updated template/tests; `status --json` now reports app version + daemon API version |
| G10 | Low | `pyproject.toml` had Pre-Alpha classifier at 1.0.0 and `setuptools>=68` too low for PEP 639 license metadata | Bumped build requirement to `setuptools>=77`, classifier `5 - Production/Stable`; tests |
| G11 | Low | RELEASE.md mentioned `[Unreleased]`/SQL assets inconsistently; README "Planned modules" stale | Added CHANGELOG `[Unreleased]` section, corrected RELEASE wording to Desktop/XML/udev assets, renamed README heading "Supported modules", added private-vulnerability-reporting checklist item |
| G12 | Low | Desktop entry used two main categories and GUI didn't set desktop file name (Wayland app-id mismatch) | Categories now `Settings;HardwareSettings;`; `QApplication.setDesktopFileName("msi-center")`; tests |
| G13 | Low | M7 tests were mostly text-presence checks and missed CI/package/udev issues | Added structural checks: udev number <73 + legacy scanner, valid CI package names/non-root builder ordering, runtime package dependency coverage, `check()`/checkdepends, metadata/desktop/app-id, status `api_version`; existing makepkg SRCINFO diff retained (skips as root) |

### Disposition

All Audit 9 findings fixed test-first. Arch CI packaging job now uses valid package
names and a non-root builder so lint/mypy/pytest/desktop/systemd/namcap/SRCINFO/wheel
steps can execute; udev `uaccess` rule is numbered correctly; runtime dependencies,
`check()`, desktop integration, status API version and docs are corrected. Test suite
grew from 431 to 435 passing tests; `ruff check src tests` clean; `mypy` clean (65 source
files); local `makepkg --printsrcinfo` matches `.SRCINFO`, `desktop-file-validate`
passes, `systemd-analyze verify` passes, `bash -n` passes. Residual/external items
remain explicitly pending: a real GitHub Actions Arch run and package-level `namcap`
observation (namcap absent locally), AUR publication, git tag + real release-tarball
checksum replacing `SKIP`, clean-machine `pacman` install/upgrade/uninstall test, and
hardware smoke tests/M3.5.

---

## Audit 10 — Release execution (2026-12-21)

- **Reviewer:** Claude Opus 5.5 (read-only logical audit of git history, release tarball builder, PKGBUILD/checksum pinning, M3.5 documentation, privacy, and test coverage)
- **Scope:** Local release execution (`scripts/build-release-tarball.sh`, `packaging/arch/PKGBUILD`, `packaging/arch/.SRCINFO`, `.gitignore`, `tests/test_m7_packaging.py`, `CHANGELOG.md`, `README.md`, `docs/RELEASE.md`, `docs/ROADMAP.md`, `docs/USER_GUIDE.md`, `docs/ARCHITECTURE.md`, `docs/HANDOFF.md`)

### Findings & resolution

| ID | Severity | Finding | Resolution |
|---|---|---|---|
| H1 | High | Docs claimed annotated `v1.0.0` tag existed while `git tag -l` was empty | Completed all non-packaging fixes, pinned checksum in a clean packaging-only commit, and created annotated local tag `v1.0.0` as the final step before verifying |
| H2 | High | Docs marked Audit 10 complete while `docs/AUDIT.md` stopped at Audit 9 | Added this Audit 10 section with all findings and resolutions |
| H3 | High | `scripts/build-release-tarball.sh` output depended on builder's `umask` (`022` vs `002` vs `077` gave different hashes) | Added `umask 022`, `git -c core.autocrlf=false archive`, and `tar --mode='u+rwX,go+rX,go-w'`; added umask `022`/`002`/`077` byte-identity test |
| M1 | Medium | Temporary `temp: release execution prep for hash computation` commit at HEAD | Replaced with clean release-execution and packaging-pin commits before tagging `v1.0.0` |
| M2 | Medium | `CHANGELOG.md` placed 1.0.0 polish and release-execution entries under `[Unreleased]` instead of `[1.0.0]` | Moved 1.0.0 entries into `[1.0.0]` while keeping an empty `## [Unreleased]` heading |
| M3 | Medium | M3.5 conclusion overstated certainty (`1585EMS2.111` was inferred from upstream issue #922, not read from this machine's EC; BIOS changed `10A` -> `311`) | Reworded M3.5 across `RELEASE.md`, `ROADMAP.md`, `USER_GUIDE.md`, `CHANGELOG.md`, `README.md`, `HANDOFF.md` to be explicitly conditional on unconfirmed EC firmware |
| M4 | Medium | No test verified `PKGBUILD` `sha256sums[0]` against an actual build from `v1.0.0` | Added `test_pkgbuild_checksum_matches_tagged_release_tarball` (runs when `packaging/` and `v1.0.0` tag exist) |
| L1 | Low | `docs/USER_GUIDE.md` local `makepkg` instructions overwrote `sha256sums=` instead of verifying against the pinned checksum | Updated instructions to override only `source=` so `makepkg` verifies the local tarball against the pinned sha256 |
| L2 | Low | Hard-coded `--mtime` in tarball builder, no `pyproject.toml` version check, no warning for non-tag refs | Switched `--mtime` to latest commit touching packaged files (`git log -1 --format=%ct "$ref" -- . ':(exclude)packaging'`), added `pyproject.toml` version check + test, added non-tag warning |
| L3 | Low | Sidecar `.sha256` stored `dist/msi-center-1.0.0.tar.gz` instead of basename, breaking `sha256sum -c` next to uploaded asset | Builder now runs `sha256sum` inside output directory so `.sha256` records `msi-center-1.0.0.tar.gz` |
| L4 | Low | `.gitignore` did not exclude `makepkg` build artifacts under `packaging/arch/` | Added `packaging/arch/src/`, `packaging/arch/pkg/`, `packaging/arch/*.pkg.tar.*`, `packaging/arch/msi-center-*.tar.gz` and test |
| L5 | Low | Privacy/placeholder polish: absolute `/home/...` paths in `HANDOFF.md`, `E1585IMS.10A` in `ARCHITECTURE.md` `[fan_curve]` example, personal author email note before push | Replaced absolute home paths in `HANDOFF.md`, labeled `ARCHITECTURE.md` `[fan_curve]` example as placeholder only, added pre-push author-email check note in `RELEASE.md` |
| L6 | Low | Arch CI container (`archlinux:base-devel`) has no `git`, so git-dependent tarball tests skip there (still run in Ubuntu CI job) | Noted as expected behavior; Ubuntu CI executes the full git tarball suite |

### Disposition

All Audit 10 findings fixed test-first. Test suite grew from 437 to 440 passing tests in
the repository checkout (433 passed, 7 skipped in the extracted release tarball where
`packaging/` and `.git` are absent). `ruff check src tests`, `mypy` (65 source files),
`bash -n`, `desktop-file-validate`, patched `systemd-analyze verify`, `makepkg
--printsrcinfo` diff, umask-invariant tarball reproducibility (`022`/`002`/`077`),
`sha256sum -c`, and `v1.0.0` tag-to-PKGBUILD checksum verification all pass. External
maintainer/hardware items remain explicitly pending: GitHub remote/push/CI/asset upload,
AUR publication, `namcap` observation, clean-machine `pacman` install/upgrade/uninstall,
migration notice publication, and M3.5/hardware smoke tests.

## Audit 11 — installed package on the reference machine (2026-12-23)

Scope: daemon authorization, stores, hardware write paths, systemd/D-Bus/Polkit/udev
assets, then a real package build and install on CachyOS (Python 3.14).

### Findings & resolution

| ID | Severity | Finding | Resolution |
|---|---|---|---|
| H1 | High | Package `check()` failed on Python 3.14: `_decode_json` relied on `RecursionError`, which `json.loads` no longer raises at the tested depth. The 3.12 development venv hid it | Added an explicit 32-level nesting limit (`MAX_JSON_DEPTH`) with tests |
| M1 | Medium | An AC change that landed during a profile apply was absorbed by the apply's own state refresh, so auto-switch never ran for it (also the cause of an intermittent test failure) | The change is remembered and processed by the next telemetry poll; deterministic test added |
| L1 | Low | Deeply nested profile TOML surfaced as an internal daemon error | `RecursionError` is mapped to `ValidationError` |
| L2 | Low | `msi-ec` 0.19 reports fan speed in RPM but status labelled it `%` | Unit now follows the driver version |
| L3 | Low | The service operation lock is held during Polkit prompts, so an unanswered prompt can delay other writes for up to 120 s | Open |

### Disposition

H1, M1, L1 and L2 were fixed test-first and ship in 1.0.1. The `v1.0.0` tag stays as local
history and must not be published.
