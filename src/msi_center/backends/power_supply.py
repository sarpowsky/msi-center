"""Battery backend (power_supply sysfs)."""

from __future__ import annotations

import re

from msi_center.backends.host import HostSystem
from msi_center.core.errors import BackendError
from msi_center.core.models import BatteryInfo

_POWER_SUPPLY_BASE = "/sys/class/power_supply"
_BATTERY_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*\Z")
CHARGE_LIMIT_ATTRIBUTE = "charge_control_end_threshold"


def validate_battery_name(name: str) -> str:
    if not isinstance(name, str) or _BATTERY_NAME.fullmatch(name) is None:
        raise ValueError(f"invalid battery name: {name!r}")
    return name


def charge_limit_path(name: str) -> str:
    return f"{_POWER_SUPPLY_BASE}/{validate_battery_name(name)}/{CHARGE_LIMIT_ATTRIBUTE}"


def read_charge_limit(host: HostSystem, name: str) -> int | None:
    return host.read_int(charge_limit_path(name))


def derived_charge_start(end: int | None) -> int | None:
    """msi-ec derives charge_control_start_threshold from the end threshold (end - 10)."""
    if end is None:
        return None
    return max(0, end - 10)


def write_charge_control_end_threshold(
    host: HostSystem, battery_name: str, value: int
) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 100:
        raise ValueError(f"invalid charge limit: {value!r} (must be an integer 0..100)")
    path = charge_limit_path(battery_name)
    try:
        host.write_text(path, f"{value}\n")
    except OSError as exc:
        raise BackendError(f"battery charge limit write failed: {exc}") from exc


def _health_percent(host: HostSystem, prefix: str) -> int | None:
    for full_name, design_name in (
        ("energy_full", "energy_full_design"),
        ("charge_full", "charge_full_design"),
    ):
        full = host.read_int(f"{prefix}/{full_name}")
        design = host.read_int(f"{prefix}/{design_name}")
        if full is not None and design is not None and design > 0 and full >= 0:
            return round(100 * full / design)
    return None


def read_ac_online(host: HostSystem) -> bool | None:
    """Return True if any AC adapter is online, False if all are offline, None if absent."""
    found = False
    online_any = False
    for name in host.listdir(_POWER_SUPPLY_BASE):
        prefix = f"{_POWER_SUPPLY_BASE}/{name}"
        if not host.is_dir(prefix):
            continue
        kind = host.read_text(f"{prefix}/type")
        if kind is not None and kind.lower() == "battery":
            continue
        online = host.read_int(f"{prefix}/online")
        if online is None:
            continue
        found = True
        if online != 0:
            online_any = True
    if found:
        return online_any
    saw_charging = False
    saw_discharging = False
    for name in host.listdir(_POWER_SUPPLY_BASE):
        prefix = f"{_POWER_SUPPLY_BASE}/{name}"
        if not host.is_dir(prefix):
            continue
        kind = host.read_text(f"{prefix}/type")
        if kind is not None and kind.lower() != "battery":
            continue
        if kind is None and not name.upper().startswith("BAT"):
            continue
        scope = host.read_text(f"{prefix}/scope")
        if scope is not None and scope.lower() != "system":
            continue
        status = host.read_text(f"{prefix}/status")
        if status is None:
            continue
        token = status.lower()
        if token in {"charging", "full"}:
            saw_charging = True
        elif token == "discharging":
            saw_discharging = True
    if saw_charging:
        return True
    if saw_discharging:
        return False
    return None


def read_batteries(host: HostSystem) -> tuple[BatteryInfo, ...]:
    batteries: list[BatteryInfo] = []
    for name in host.listdir(_POWER_SUPPLY_BASE):
        prefix = f"{_POWER_SUPPLY_BASE}/{name}"
        if not host.is_dir(prefix):
            continue
        kind = host.read_text(f"{prefix}/type")
        if kind is not None:
            if kind.lower() != "battery":
                continue
        elif not name.upper().startswith("BAT"):
            continue
        scope = host.read_text(f"{prefix}/scope")
        if scope is not None and scope.lower() != "system":
            # Peripheral batteries (e.g. MagSafe cables) also report type=Battery.
            continue
        charge_limit = host.read_int(f"{prefix}/{CHARGE_LIMIT_ATTRIBUTE}")
        batteries.append(
            BatteryInfo(
                name=name,
                capacity_percent=host.read_int(f"{prefix}/capacity"),
                status=host.read_text(f"{prefix}/status"),
                charge_limit=charge_limit,
                charge_start=derived_charge_start(charge_limit),
                health_percent=_health_percent(host, prefix),
            )
        )
    return tuple(batteries)
