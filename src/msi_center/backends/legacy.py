"""Detection of legacy msi-katana-rgb artifacts (read-only, never deletes)."""

from __future__ import annotations

import re

from msi_center.backends.host import HostSystem
from msi_center.core.models import LegacyUdevRule

LEGACY_INSTALL_PATHS = (
    "/opt/msi-katana-rgb",
    "/usr/local/bin/msi-katana-rgb",
    "/usr/share/applications/msi-katana-rgb.desktop",
)

_UDEV_RULES_DIR = "/etc/udev/rules.d"
_NEW_RULE_NAME = "70-msi-center.rules"
_VENDOR_CLAUSE = re.compile(
    r'(?:ATTRS\{idVendor\}\s*==\s*"1462"|ID_VENDOR_ID\s*==\s*"1462")'
)
_MODE_0666 = re.compile(r'MODE\s*={1,2}\s*"0666"')


def _active_lines(text: str) -> list[str]:
    lines: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if line:
            lines.append(line)
    return lines


def scan_legacy_udev_rules(host: HostSystem) -> tuple[LegacyUdevRule, ...]:
    rules: list[LegacyUdevRule] = []
    for entry in host.listdir(_UDEV_RULES_DIR):
        if not entry.endswith(".rules") or entry == _NEW_RULE_NAME:
            continue
        logical = f"{_UDEV_RULES_DIR}/{entry}"
        text = host.read_text(logical)
        if text is None:
            continue
        active_lines = _active_lines(text)
        mentions_msi_vendor = any(_VENDOR_CLAUSE.search(line) for line in active_lines)
        is_katana_file = "katana" in entry.lower()
        if not (mentions_msi_vendor or is_katana_file):
            continue
        mode_0666 = any(_MODE_0666.search(line) for line in active_lines)
        rules.append(LegacyUdevRule(path=logical, mode_0666=mode_0666))
    return tuple(rules)


def scan_legacy_paths(host: HostSystem) -> tuple[str, ...]:
    return tuple(path for path in LEGACY_INSTALL_PATHS if host.exists(path))
