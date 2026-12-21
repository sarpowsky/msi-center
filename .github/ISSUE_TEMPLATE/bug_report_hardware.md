---
name: Hardware bug report
about: Report a hardware, daemon, CLI or GUI problem with redacted diagnostics
title: "[Hardware] "
labels: bug
---

## Summary

Describe what you expected and what happened.

## Environment

- Laptop model / DMI board (e.g. Katana 15 B12VGK, MS-1585):
- Distribution and kernel:
- `msi-center --version` and daemon `api_version` from `msi-center status --json`:
- `msi-ec` installed version/source (DKMS/in-tree) and whether it loads:
- Display/compositor if GUI-related:

## Diagnostics

Attach the output of the redacted dump command:

```bash
msi-center doctor --json --dump
```

`doctor --dump` is already redacted to allowlisted fields. **Never include DMI serial
numbers, product UUIDs, `HID_UNIQ`, or other secrets/private identifiers in issues,
logs or screenshots** — redact them before pasting any logs (`journalctl -u
msi-centered -b`).

## Steps to reproduce

1.
2.
3.

## Additional context

- Module/feature involved (Lighting/Performance/Battery/System Controls/Fan & Thermal/
  Profiles/System):
- Availability status/reason from `msi-center module list --json`:
- If fan curves are involved: verify `[experimental] fan_curves` setting, exact board
  profile/firmware match, and reset to `mode = auto` before reporting.
