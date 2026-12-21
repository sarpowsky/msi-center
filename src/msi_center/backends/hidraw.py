"""Read-only enumeration of hidraw devices via sysfs uevent files."""

from __future__ import annotations

import re
import stat

from msi_center.backends.host import HostSystem
from msi_center.core.models import HidrawDevice

_HIDRAW_BASE = "/sys/class/hidraw"
_HIDRAW_NAME = re.compile(r"^hidraw(\d+)$")


def _sort_key(name: str) -> tuple[int, str]:
    match = _HIDRAW_NAME.match(name)
    return (int(match.group(1)) if match else -1, name)


def parse_uevent(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in text.splitlines():
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()
    return values


def parse_hid_id(hid_id: str | None) -> tuple[int | None, int | None]:
    if not hid_id:
        return None, None
    parts = hid_id.split(":")
    if len(parts) < 3:
        return None, None
    try:
        vid = int(parts[-2], 16)
        pid = int(parts[-1], 16)
    except ValueError:
        return None, None
    return vid, pid


def enumerate_hidraw(host: HostSystem) -> tuple[HidrawDevice, ...]:
    devices: list[HidrawDevice] = []
    names = [name for name in host.listdir(_HIDRAW_BASE) if _HIDRAW_NAME.match(name)]
    for name in sorted(names, key=_sort_key):
        uevent_text = host.read_text(f"{_HIDRAW_BASE}/{name}/device/uevent")
        if uevent_text is None:
            continue
        values = parse_uevent(uevent_text)
        vid, pid = parse_hid_id(values.get("HID_ID"))
        node = f"/dev/{name}"
        node_exists = host.exists(node)
        mode: int | None = None
        if node_exists:
            try:
                mode = stat.S_IMODE(host.path(node).stat().st_mode)
            except OSError:
                node_exists = False
        devices.append(
            HidrawDevice(
                name=name,
                node=node,
                vid=vid,
                pid=pid,
                product_name=values.get("HID_NAME"),
                node_exists=node_exists,
                mode=mode,
                world_writable=mode is not None and bool(mode & 0o002),
            )
        )
    return tuple(devices)
