"""Read-only probe of the msi-ec platform driver."""

from __future__ import annotations

from dataclasses import replace

from msi_center.backends.host import HostSystem
from msi_center.backends.modules import (
    find_module_file,
    is_module_loaded,
    modules_load_names,
    read_module_version,
)
from msi_center.core.errors import BackendError
from msi_center.core.models import MsiEcInfo

MSI_EC_BASE = "/sys/devices/platform/msi-ec"

MSI_EC_ATTRIBUTE_NAMES = (
    "webcam",
    "webcam_block",
    "fn_key",
    "win_key",
    "usb_power_share",
    "cooler_boost",
    "shift_mode",
    "available_shift_modes",
    "fan_mode",
    "available_fan_modes",
    "super_battery",
    "fw_version",
    "fw_release_date",
)

MSI_EC_WRITABLE_ATTRIBUTES = frozenset(
    {
        "shift_mode",
        "fan_mode",
        "cooler_boost",
        "super_battery",
        "webcam",
        "webcam_block",
        "fn_key",
        "win_key",
        "usb_power_share",
    }
)
MSI_EC_BOOL_ATTRIBUTES = frozenset(
    {
        "cooler_boost",
        "super_battery",
        "webcam",
        "webcam_block",
        "usb_power_share",
    }
)
_MSI_EC_CHOICE_ATTRIBUTES = frozenset({"available_shift_modes", "available_fan_modes"})
_BOOL_TRUE = frozenset({"on", "1", "true", "yes"})
_BOOL_FALSE = frozenset({"off", "0", "false", "no"})


def split_choices(raw: str | None) -> tuple[str, ...]:
    """Split a space/newline-separated msi-ec choice list, preserving order."""
    if not raw:
        return ()
    seen: list[str] = []
    for token in raw.split():
        if token not in seen:
            seen.append(token)
    return tuple(seen)


class MsiEcBackend:
    """Allowlisted access to msi-ec platform attributes discovered at probe time."""

    def __init__(self, host: HostSystem) -> None:
        self._host = host

    @staticmethod
    def _validate_read_name(name: str) -> None:
        if name not in MSI_EC_ATTRIBUTE_NAMES:
            raise ValueError(f"unlisted msi-ec attribute: {name!r}")

    def attribute_exists(self, name: str) -> bool:
        self._validate_read_name(name)
        return self._host.exists(f"{MSI_EC_BASE}/{name}")

    def read_attribute(self, name: str) -> str | None:
        self._validate_read_name(name)
        return self._host.read_text(f"{MSI_EC_BASE}/{name}")

    def choices(self, name: str) -> tuple[str, ...]:
        if name not in _MSI_EC_CHOICE_ATTRIBUTES:
            raise ValueError(f"not a choice list attribute: {name!r}")
        return split_choices(self.read_attribute(name))

    def read_bool(self, name: str) -> bool | None:
        self._validate_read_name(name)
        if name not in MSI_EC_BOOL_ATTRIBUTES:
            raise ValueError(f"not a boolean msi-ec attribute: {name!r}")
        raw = self.read_attribute(name)
        if raw is None:
            return None
        token = raw.strip().lower()
        if token in _BOOL_TRUE:
            return True
        if token in _BOOL_FALSE:
            return False
        return None

    def write_attribute(self, name: str, value: str) -> None:
        if name not in MSI_EC_WRITABLE_ATTRIBUTES:
            raise ValueError(f"msi-ec attribute is not writable: {name!r}")
        if (
            not isinstance(value, str)
            or not value
            or not value.isprintable()
            or any(char.isspace() for char in value)
        ):
            raise ValueError(f"invalid value for {name}: {value!r}")
        try:
            self._host.write_text(f"{MSI_EC_BASE}/{name}", f"{value}\n")
        except OSError as exc:
            raise BackendError(f"msi-ec write {name} failed: {exc}") from exc

    def source(self, name: str) -> str:
        self._validate_read_name(name)
        return f"{MSI_EC_BASE}/{name}"


def _read_attributes(host: HostSystem, platform_present: bool) -> dict[str, str]:
    attributes: dict[str, str] = {}
    if platform_present:
        for name in MSI_EC_ATTRIBUTE_NAMES:
            value = host.read_text(f"{MSI_EC_BASE}/{name}")
            if value is not None:
                attributes[name] = value
    return attributes


def _read_readings(host: HostSystem, platform_present: bool) -> dict[str, int | None]:
    def reading(relative_path: str) -> int | None:
        if not platform_present:
            return None
        return host.read_int(f"{MSI_EC_BASE}/{relative_path}")

    return {
        "cpu_temperature_c": reading("cpu/realtime_temperature"),
        "cpu_fan_speed": reading("cpu/realtime_fan_speed"),
        "gpu_temperature_c": reading("gpu/realtime_temperature"),
        "gpu_fan_speed": reading("gpu/realtime_fan_speed"),
    }


def probe_msi_ec(host: HostSystem, kernel_release: str) -> MsiEcInfo:
    loaded = is_module_loaded(host, "msi_ec")
    listed = "msi_ec" in modules_load_names(host)
    module_file = find_module_file(host, "msi-ec", kernel_release)
    module_version = read_module_version(host, "msi_ec", module_file)
    platform_present = host.is_dir(MSI_EC_BASE)

    attributes = _read_attributes(host, platform_present)
    readings = _read_readings(host, platform_present)
    return MsiEcInfo(
        loaded=loaded,
        listed_in_modules_load=listed,
        module_file=module_file,
        module_version=module_version,
        platform_device_present=platform_present,
        attributes=attributes,
        cpu_temperature_c=readings["cpu_temperature_c"],
        cpu_fan_speed=readings["cpu_fan_speed"],
        gpu_temperature_c=readings["gpu_temperature_c"],
        gpu_fan_speed=readings["gpu_fan_speed"],
    )


def probe_msi_ec_telemetry(host: HostSystem, base: MsiEcInfo) -> MsiEcInfo:
    """Refresh only volatile msi-ec attributes/readings for telemetry polling."""
    if not base.platform_device_present:
        return base
    readings = _read_readings(host, True)
    return replace(
        base,
        attributes=_read_attributes(host, True),
        cpu_temperature_c=readings["cpu_temperature_c"],
        cpu_fan_speed=readings["cpu_fan_speed"],
        gpu_temperature_c=readings["gpu_temperature_c"],
        gpu_fan_speed=readings["gpu_fan_speed"],
    )
