# Release Guide and Checklist

## Versioning (SemVer)

- **Application/package version** (`pyproject.toml`, `src/msi_center/__init__.py`,
  PKGBUILD/changelog) follows SemVer `MAJOR.MINOR.PATCH`. Current release: `1.0.0`.
- **Daemon D-Bus API version** (`API_VERSION = "1"` in `core/service.py`,
  `GetInfo().api_version`, interface `org.msicenter.Daemon1`) is versioned separately:
  additive methods/settings keep API `1`; breaking signature/semantic changes require a
  new API version/interface (`Daemon2`) and a major app bump. Clients check the reported
  `api_version`.
- Tag format: `v<version>` (e.g. `v1.0.0`). Changelog keeps `[Unreleased]` plus a dated
  section per release. The reference board hardware caveats must stay in the changelog
  and README until validated (M3.5).
- Profile files keep `schema_version = 1`; bump and migrate explicitly if needed.

## Release tarball and checksum

The Arch package source is a deterministic release asset, not GitHub's auto-generated
tag archive (whose bytes/checksum can change and would also be self-referential if the
tag tree contained its own checksum in `PKGBUILD`):

- **Asset URL:** `https://github.com/sarpowsky/msi-center/releases/download/v1.0.0/msi-center-1.0.0.tar.gz`
  (`packaging/arch/PKGBUILD` `source=` and `.SRCINFO`).
- **Builder:** `scripts/build-release-tarball.sh [VERSION [REF [OUTPUT]]]`. It validates
  `pyproject.toml` version at the target ref, warns if `REF` is not an annotated tag,
  normalizes `umask 022` and file modes (`u+rwX,go+rX,go-w`), runs
  `git -c core.autocrlf=false archive` from the annotated tag excluding `packaging/`
  (AUR packaging records the archive checksum), then repacks with sorted entries,
  normalized root ownership, commit-based mtime (from the latest commit touching
  packaged files so packaging-only commits keep the hash stable) and `gzip -n -9` so
  repeated builds of the same source tree are byte-identical across environments and
  umasks. The archive contains a single top-level `msi-center-1.0.0/` directory and
  its sidecar `.sha256` stores the archive basename so `sha256sum -c` works directly.
- **Local verification:** build `dist/msi-center-1.0.0.tar.gz` twice and compare bytes,
  compute `sha256sum`, and put that real 64-hex digest in `PKGBUILD`
  `sha256sums=()`; regenerate `.SRCINFO` with `makepkg --printsrcinfo`. The checksum in
  the repository was computed from this reproducible local tarball.
- **Pending maintainer step:** the asset has not been uploaded to GitHub yet (no remote
  and `gh` is not authenticated), so the release URL is not live until the exact
  `dist/msi-center-1.0.0.tar.gz` file is uploaded unchanged as a release asset. Upload
  the exact file (never regenerate/rename it after recording the checksum), and publish
  release notes from `CHANGELOG.md`. Until then `makepkg` will fail to fetch the source;
  for local package testing override `source=` with the local tarball as described in
  `docs/USER_GUIDE.md`.

Local git state at release execution: repository initialized on `main`, M1–M7 baseline
imported, release-execution changes committed, annotated tag `v1.0.0` created locally.
**No remote is configured and nothing has been pushed**; the tag/release is local-only.

## Release checklist

### Code and quality gates

- [x] `.venv/bin/python -m pytest` all green (440 passing in the repository checkout;
      release tarball runs with packaging/git-dependent tests skipped).
- [x] `.venv/bin/ruff check src tests` clean.
- [x] `.venv/bin/mypy` clean (65 source files).
- [x] Logical audit completed and findings fixed/recorded in `docs/AUDIT.md` (Audit 10).
- [x] `CHANGELOG.md` updated (features, fixes, API version, known limitations).

### Hardware smoke (required before calling a board release-verified)

- [ ] M3.5 upstream `msi-ec` loaded for `MS-1585` EC firmware (or alternate supported
  board) and `doctor` reports `msi_ec_ready`. Upstream main 0.19 supports the
  `1585EMS2.1` family, but the reference machine still runs the older rejecting DKMS
  build `r580.ecd3fbd` (0.12); see the M3.5 section below.
- [ ] M4 Performance shift/fan/Cooler Boost write + read-back.
- [ ] M4 Battery charge limit read-back/derived start and Super Battery warning.
- [ ] M5 profiles/auto-switch on AC unplug/replug, boot restore with bounded wait and
  resume hidraw renumbering.
- [ ] M6 `system_controls` toggles/LED and (only with a verified profile) experimental
  fan curve write/revert in a controlled environment.
- [ ] Physical Lighting HID write and save-to-flash persists across reboot.
- [ ] Root-level `systemd` unit end-to-end test (sysfs write, `/dev/hidraw*` open, and
  debugfs `/sys/kernel/debug/ec/ec0/io` access when fan curves are enabled).
- [ ] Real systemd service enable/start/stop and Polkit allow/deny on an installed
  package.

### Packaging validation

- [x] `systemd-analyze verify` on a copy of `contrib/msi-centered.service` with
      `ExecStart=/bin/true` (the unit test patches ExecStart for the host check;
      inspect warnings).
- [x] `desktop-file-validate contrib/msi-center.desktop`.
- [x] `bash -n packaging/arch/PKGBUILD packaging/arch/msi-center.install`; `.SRCINFO`
  matches PKGBUILD metadata (`makepkg --printsrcinfo`).
- [x] `sha256sums=('SKIP')` replaced with the real reproducible release-tarball
  checksum and `source=` pointed at the release asset URL (asset upload still pending;
  see "Release tarball and checksum").
- [ ] `makepkg -si` in a clean Arch/CachyOS environment; package owns expected paths
  (CLI/daemon/GUI scripts, systemd unit, D-Bus policy, Polkit policy, udev rule,
  `/etc/msi-center/config.toml` backup, desktop + icon, docs/licenses).
- [ ] `namcap` on PKGBUILD and built package clean (or justify warnings). The Arch CI
  job runs `namcap packaging/arch/PKGBUILD`; package-level namcap and GitHub CI green
  run are still pending verification because namcap is not installed locally and the
  repository has not been pushed.
- [ ] Test upgrade from previous release, uninstall leaves `/var/lib` state and
  `/etc` config backup appropriately, and no unowned files are deleted.
- [x] Desktop/XML/udev assets validated by tests; wheel contains `MS-1585.toml` and
  all new modules/data.
- [ ] Enable GitHub private vulnerability reporting (or update the security link in
  `.github/ISSUE_TEMPLATE/config.yml`).

### Migration and publication

- [x] Local git repository initialized (`main`), M1–M7 baseline and release-execution
  commits created, annotated local tag `v1.0.0` created; reproducible release tarball
  built locally and checksum recorded in PKGBUILD/.SRCINFO. **Not pushed; no remote.**
- [ ] Push repository and `v1.0.0` tag to GitHub (review commit author email /
  GitHub noreply preference before first push), upload the exact release tarball as a
  release asset, and publish GitHub release notes from `CHANGELOG.md`; observe GitHub
  Actions (including the Arch packaging job) green.
- [ ] Push `PKGBUILD`, `.SRCINFO`, `.install` to AUR (`msi-center`; optional
  `msi-center-git` if desired) after the release asset URL is live.
- [ ] Publish the final migration notice in the old `msi-katana-rgb` repo using
  `docs/MSI_KATANA_RGB_MIGRATION.md` (its uninstaller/release removes its own legacy
  paths; `msi-center` never deletes unowned files and offers
  `sudo msi-center migrate-katana-rgb`).
- [ ] Verify documented install, quick start, troubleshooting (`doctor`), conflicts
  (MControlCenter/isw+ec_sys/TLP/PPD/OpenRGB), experimental fan-curve reset guidance and
  board-profile contribution workflow on a clean machine.

## M3.5 upstream `msi-ec` investigation (2026-12-21)

Read-only source/issue review only — no DKMS rebuild/install/modprobe and no raw EC
access were performed:

- **Installed reference machine:** `msi-ec-dkms-git r580.ecd3fbd-1`, source at
  `/usr/src/msi-ec-r580.ecd3fbd/msi-ec.c`, `MODULE_VERSION("0.12")`. Its
  `ALLOWED_FW_G2_1` exact list contains `1585EMS1.112/113/115`, `1585EMS2.110`
  (Katana 15 B12VGK) and `1585EMS2.115` (B12VFK), but not `1585EMS2.111`. Kernel
  journal still reports `msi_ec: Your firmware version is not supported!` and there is
  no `/sys/devices/platform/msi-ec` device.
- **Upstream `MControlSuite/msi-ec` main (observed 2026-12-21):** commit `92102fc1`
  (2026-12-15), `MODULE_VERSION("0.19")`. It truncates the EC version string to 10
  characters (dropping the update suffix) and its `ALLOWED_FW_G2_1` entries are
  `1585EMS1.1` (Creator M16 B13VF / Katana 15 B13VGK / Pulse 15 B13VGK) and
  `1585EMS2.1` (Katana 15 B12VEK / B12VFK / B12VGK). Thus the upstream main config
  matches the `1585EMS2.1xx` family, including `1585EMS2.111`, and upstream also added
  hwmon fan RPM reporting (module 0.19). Related history: PR #759 (merged 2026-06-25)
  added Katana 15 B12VEK `1585EMS2.111`; issue #922 (open, 2026-12-17) reports a Katana
  15 B12VGK `1585EMS2.111` still rejected by an older installed driver and requests
  hwmon fan inputs.
- **Reference identity note:** DMI `bios_version` read during release prep is
  `E1585IMS.311`; earlier handoff/docs recorded `E1585IMS.10A`. The exact EC firmware
  string was not read from the EC in this session (raw EC access intentionally avoided),
  so it must be confirmed through the updated driver's normal `fw_version` sysfs
  attribute after a maintainer-approved driver update.
- **Conclusion:** the exact EC firmware string on this machine has not been read (the
  only firm local evidence is that `msi-ec` 0.12 rejects it, so it is neither
  `1585EMS2.110` nor `1585EMS2.115`, and BIOS moved from `E1585IMS.10A` to
  `E1585IMS.311`). **If** the board's EC firmware is in the `1585EMS2.1xx` family
  (presumed from upstream issue #922 on the same model, unconfirmed on this machine),
  upstream `msi-ec` main (0.19)'s truncated `1585EMS2.1` match should accept it once
  the installed DKMS package is updated, making the board testable — but this is **not
  hardware-validated** and the reference machine was not changed. Do not force
  `firmware=` module parameters or copy another board's config; do not add unverified
  `[fan_curve]` offsets (MS-1585 still ships none).
- **Safe maintainer verification path:** (1) update/reinstall `msi-ec` through normal
  package/upstream channels so `modinfo msi-ec` reports 0.19+; (2) power-cycle/reboot
  normally, confirm journal has no rejection and `/sys/devices/platform/msi-ec/fw_version`
  exists/readable; (3) run `msi-center doctor` expecting `msi_ec_ready`; (4) execute the
  hardware smoke checklist above stepwise in a controlled environment, starting with
  read-only state, then M4 writes/read-back, M5 automation/restore, M6
  `system_controls`, and only with a hardware-verified board profile the experimental
  fan curve with reset/auto-revert checks.

## Rollback

- Uninstall/disable `msi-centered`; `msi-katana-rgb` legacy artifacts are only removed
  by the explicit migration command or the old app's uninstaller, so users who need to
  roll back can keep/reinstall them. State remains under `/var/lib/msi-center` and
  admin config under `/etc/msi-center/config.toml` (pacman `.pacnew`/backup semantics).
- For experimental fan curves, apply `mode = auto` or power off fully before
  uninstalling and remove `fan_thermal` from boot restore/auto-switch profiles.
- A bad release asset can be withdrawn, but because `PKGBUILD` pins its sha256, never
  replace an uploaded asset under the same tag/URL with different bytes; publish a new
  patch release instead.

## Known residual items at 1.0.0

- M3.5: upstream `msi-ec` main 0.19 matches the `1585EMS2.1` family (expected to cover
  the reference board if its unconfirmed EC firmware is `1585EMS2.1xx`), while the
  reference machine still runs the older rejecting DKMS build (0.12); M4/M5/M6 hardware
  smoke on a supported board, physical Lighting HID/flash test and root-level systemd
  unit test remain pending after a normal driver update.
- Local-only release state: git repository and annotated `v1.0.0` tag exist locally
  with no remote/push; release tarball `dist/msi-center-1.0.0.tar.gz` and its sha256 are
  prepared, but the exact asset is not uploaded to GitHub yet, so the PKGBUILD source URL
  is not live until that maintainer step. AUR publication, GitHub Actions run/release
  notes and clean-machine `makepkg`/pacman install/upgrade/uninstall verification remain
  pending.
- `namcap` is not available in the development environment; it is wired into the Arch
  CI job and remains to be observed clean on the built package. The security-advisory
  link in issue template config requires private vulnerability reporting to be enabled
  on the repository once created/pushed.
