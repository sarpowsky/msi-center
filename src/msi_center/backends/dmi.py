"""DMI identity backend.

Only non-identifying, non-root-only allowlisted files are read. Serial numbers
and UUIDs are intentionally never opened.
"""

from __future__ import annotations

from msi_center.backends.host import HostSystem
from msi_center.core.models import DmiIdentity

_DMI_BASE = "/sys/class/dmi/id"
_ALLOWED_FIELDS = (
    "sys_vendor",
    "product_name",
    "product_version",
    "board_name",
    "bios_version",
)


def read_dmi(host: HostSystem) -> DmiIdentity:
    values: dict[str, str | None] = {}
    for field_name in _ALLOWED_FIELDS:
        value = host.read_text(f"{_DMI_BASE}/{field_name}")
        values[field_name] = value or None
    return DmiIdentity(**values)
