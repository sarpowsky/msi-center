# MSI Katana RGB → MSI Center migration notice

`msi-katana-rgb` has been folded into **msi-center** as its **Lighting** module, with
the same 4-zone keyboard RGB features (presets, effects, speed/direction, apply
temporarily or save-to-flash) and the same HID protocol behavior. New development,
bug fixes and additional modules (Performance, Battery, Dashboard, System Controls,
experimental fan curves, Profiles & Automation) happen in `msi-center`:

<https://github.com/sarpowsky/msi-center>

## What to do

1. Install `msi-center` from the AUR/source and enable the daemon:
   ```bash
   sudo systemctl enable --now msi-centered
   ```
2. Check your machine:
   ```bash
   msi-center doctor
   ```
   `doctor` flags the old legacy artifacts, including the world-writable udev rule:
   - `/etc/udev/rules.d/99-msi-katana-rgb.rules` (`MODE="0666"`)
   - `/opt/msi-katana-rgb`
   - `/usr/local/bin/msi-katana-rgb`
   - the legacy desktop entry
3. Remove only those legacy artifacts with the explicit migration command (asks for
   confirmation, or use `--yes`):
   ```bash
   sudo msi-center migrate-katana-rgb
   ```
   This also reloads udev rules so the old `0666` rule does not stay alongside the new
   `uaccess`-only `/usr/lib/udev/rules.d/70-msi-center.rules`. The `msi-center` package
   itself never deletes files it does not own.
4. Launch `msi-center-gui` or use `msi-center lighting get|set|off|presets`. Existing
   in-memory RGB colors are not imported because the Katana protocol is write-only;
   recreate a profile or preset once and optionally save to flash.

## For the old `msi-katana-rgb` release/uninstaller

The final `msi-katana-rgb` release should point users to `msi-center` and its uninstall
path should remove the files it owns (`/etc/udev/rules.d/99-msi-katana-rgb.rules`,
`/opt/msi-katana-rgb`, `/usr/local/bin/msi-katana-rgb`, legacy desktop entry) and
reload udev rules, leaving `msi-center` state/config untouched. Users who migrate with
`sudo msi-center migrate-katana-rgb` first should see no leftover legacy files and no
conflicting udev rule.
