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

## Release checklist

### Code and quality gates

- [ ] `.venv/bin/python -m pytest` all green (hardware-free fake sysfs/private-bus).
- [ ] `.venv/bin/ruff check src tests` clean.
- [ ] `.venv/bin/mypy` clean.
- [ ] Logical audit completed and findings fixed/recorded in `docs/AUDIT.md`.
- [ ] `CHANGELOG.md` updated (features, fixes, API version, known limitations).

### Hardware smoke (required before calling a board release-verified)

- [ ] M3.5 upstream `msi-ec` loaded for `MS-1585` EC firmware (or alternate supported
  board) and `doctor` reports `msi_ec_ready`.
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

- [ ] `systemd-analyze verify` on `contrib/msi-centered.service` (tests patch
  `ExecStart` for the host check; inspect warnings).
- [ ] `desktop-file-validate contrib/msi-center.desktop`.
- [ ] `bash -n packaging/arch/PKGBUILD packaging/arch/msi-center.install`; `.SRCINFO`
  matches PKGBUILD metadata (`makepkg --printsrcinfo`).
- [ ] Replace `sha256sums=('SKIP')` with the release tarball checksum before AUR
  publication.
- [ ] `makepkg -si` in a clean Arch/CachyOS environment; package owns expected paths
  (CLI/daemon/GUI scripts, systemd unit, D-Bus policy, Polkit policy, udev rule,
  `/etc/msi-center/config.toml` backup, desktop + icon, docs/licenses).
- [ ] `namcap` on PKGBUILD and built package clean (or justify warnings). The Arch CI
  job runs `namcap packaging/arch/PKGBUILD`; package-level namcap and GitHub CI green
  run are still pending verification because namcap/CI are not available locally.
- [ ] Test upgrade from previous release, uninstall leaves `/var/lib` state and
  `/etc` config backup appropriately, and no unowned files are deleted.
- [ ] Desktop/XML/udev assets validated by tests; wheel contains `MS-1585.toml` and
  all new modules/data.
- [ ] Enable GitHub private vulnerability reporting (or update the security link in
  `.github/ISSUE_TEMPLATE/config.yml`).

### Migration and publication

- [ ] Tag `v<version>` in git, build release tarball and update checksums.
- [ ] Push `PKGBUILD`, `.SRCINFO`, `.install` to AUR (`msi-center`; optional
  `msi-center-git` if desired).
- [ ] Publish GitHub release notes from `CHANGELOG.md`.
- [ ] Publish the final migration notice in the old `msi-katana-rgb` repo using
  `docs/MSI_KATANA_RGB_MIGRATION.md` (its uninstaller/release removes its own legacy
  paths; `msi-center` never deletes unowned files and offers
  `sudo msi-center migrate-katana-rgb`).
- [ ] Verify documented install, quick start, troubleshooting (`doctor`), conflicts
  (MControlCenter/isw+ec_sys/TLP/PPD/OpenRGB), experimental fan-curve reset guidance and
  board-profile contribution workflow.

## Rollback

- Uninstall/disable `msi-centered`; `msi-katana-rgb` legacy artifacts are only removed
  by the explicit migration command or the old app's uninstaller, so users who need to
  roll back can keep/reinstall them. State remains under `/var/lib/msi-center` and
  admin config under `/etc/msi-center/config.toml` (pacman `.pacnew`/backup semantics).
- For experimental fan curves, apply `mode = auto` or power off fully before
  uninstalling and remove `fan_thermal` from boot restore/auto-switch profiles.

## Known residual items at 1.0.0

- M3.5 `msi-ec` support for reference `MS-1585` EC firmware is pending; M4/M5/M6
  hardware smoke on a supported board, physical Lighting HID/flash test and root-level
  systemd unit test remain pending.
- AUR publication and git tagging require maintainer credentials/tagging in the real
  repository; package artifacts here are validated statically and by tests, not yet by
  a live AUR upload or a completed GitHub Actions run. `namcap` was not available in
  the development environment; it is wired into the Arch CI job and remains to be
  observed clean on the built package. The security-advisory link in issue template
  config requires private vulnerability reporting to be enabled on the repository.
