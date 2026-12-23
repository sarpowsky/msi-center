"""Device snapshot collection and status/dump payloads."""

from __future__ import annotations

import platform
import re
from dataclasses import dataclass, replace
from typing import Any

from msi_center import __version__
from msi_center.backends.dmi import read_dmi
from msi_center.backends.ec_sys import probe_ec_sys
from msi_center.backends.hidraw import enumerate_hidraw
from msi_center.backends.host import HostSystem
from msi_center.backends.hwmon import read_hwmon
from msi_center.backends.leds import read_leds
from msi_center.backends.legacy import scan_legacy_paths, scan_legacy_udev_rules
from msi_center.backends.msi_ec import probe_msi_ec, probe_msi_ec_telemetry
from msi_center.backends.power_supply import read_ac_online, read_batteries
from msi_center.backends.tools import probe_tools
from msi_center.core.models import (
    BatteryInfo,
    BoardProfile,
    DmiIdentity,
    EcSysInfo,
    HidrawDevice,
    HwmonReadings,
    LedInfo,
    LegacyUdevRule,
    MsiEcInfo,
    ToolStatus,
)
from msi_center.core.profiles import load_board_profile

DEFAULT_TOOL_NAMES = (
    "mcontrolcenter",
    "isw",
    "openrgb",
    "msi-perkeyrgb",
    "tlp",
    "power-profiles-daemon",
)


@dataclass(frozen=True)
class DeviceSnapshot:
    identity: DmiIdentity
    board_profile: BoardProfile | None
    kernel_release: str
    msi_ec: MsiEcInfo
    ec_sys: EcSysInfo
    hidraw_devices: tuple[HidrawDevice, ...]
    hwmon: HwmonReadings
    batteries: tuple[BatteryInfo, ...]
    leds: tuple[LedInfo, ...]
    tools: tuple[ToolStatus, ...]
    legacy_udev_rules: tuple[LegacyUdevRule, ...]
    legacy_paths: tuple[str, ...]
    ac_online: bool | None = None


def _kernel_release(host: HostSystem) -> str:
    release = host.read_text("/proc/sys/kernel/osrelease")
    if release and "/" not in release and ".." not in release:
        return release
    return platform.release()


_MUTABLE_MSI_EC_ATTRIBUTES = frozenset(
    {"shift_mode", "fan_mode", "cooler_boost", "super_battery"}
)


def _msi_ec_structural_attributes(attributes: dict[str, str]) -> tuple[Any, ...]:
    structural = tuple(
        sorted((key, value) for key, value in attributes.items()
               if key not in _MUTABLE_MSI_EC_ATTRIBUTES)
    )
    mutable_presence = tuple(
        sorted(key for key in attributes if key in _MUTABLE_MSI_EC_ATTRIBUTES)
    )
    return structural, mutable_presence


def _structural_key(snapshot: DeviceSnapshot) -> tuple[Any, ...]:
    """Capability-relevant fields; volatile temps/fans/battery % and mutable
    current settings values are excluded."""
    msi_ec = snapshot.msi_ec
    return (
        snapshot.identity,
        snapshot.board_profile,
        snapshot.kernel_release,
        (
            msi_ec.loaded,
            msi_ec.listed_in_modules_load,
            msi_ec.module_file,
            msi_ec.module_version,
            msi_ec.platform_device_present,
            _msi_ec_structural_attributes(msi_ec.attributes),
        ),
        (
            snapshot.ec_sys.loaded,
            snapshot.ec_sys.write_support,
            snapshot.ec_sys.write_support_configured,
            snapshot.ec_sys.write_support_config_files,
        ),
        tuple(
            (
                device.name,
                device.vid,
                device.pid,
                device.node_exists,
                device.mode,
                device.world_writable,
            )
            for device in snapshot.hidraw_devices
        ),
        tuple((tool.name, tool.installed, tool.running, tool.binary) for tool in snapshot.tools),
        tuple(
            (battery.name, battery.charge_limit is not None)
            for battery in snapshot.batteries
        ),
        tuple(led.name for led in snapshot.leds),
        tuple((rule.path, rule.mode_0666) for rule in snapshot.legacy_udev_rules),
        snapshot.legacy_paths,
        snapshot.ac_online,
    )


def snapshot_changed(old: DeviceSnapshot, new: DeviceSnapshot) -> bool:
    return _structural_key(old) != _structural_key(new)


def collect_snapshot(host: HostSystem) -> DeviceSnapshot:
    kernel_release = _kernel_release(host)
    identity = read_dmi(host)
    board_profile = load_board_profile(identity)
    tool_names = list(DEFAULT_TOOL_NAMES)
    if board_profile is not None:
        for name in board_profile.suggested_conflicts:
            if name not in tool_names:
                tool_names.append(name)
    return DeviceSnapshot(
        identity=identity,
        board_profile=board_profile,
        kernel_release=kernel_release,
        msi_ec=probe_msi_ec(host, kernel_release),
        ec_sys=probe_ec_sys(host),
        hidraw_devices=enumerate_hidraw(host),
        hwmon=read_hwmon(host),
        batteries=read_batteries(host),
        leds=read_leds(host),
        tools=probe_tools(host, tool_names),
        legacy_udev_rules=scan_legacy_udev_rules(host),
        legacy_paths=scan_legacy_paths(host),
        ac_online=read_ac_online(host),
    )


def collect_telemetry(host: HostSystem, base: DeviceSnapshot) -> DeviceSnapshot:
    """Refresh only volatile telemetry, keeping static probe fields from *base*."""
    return replace(
        base,
        msi_ec=probe_msi_ec_telemetry(host, base.msi_ec),
        hwmon=read_hwmon(host),
        batteries=read_batteries(host),
        ac_online=read_ac_online(host),
    )


def device_payload(identity: DmiIdentity) -> dict[str, str | None]:
    return {
        "sys_vendor": identity.sys_vendor,
        "product_name": identity.product_name,
        "product_version": identity.product_version,
        "board_name": identity.board_name,
        "bios_version": identity.bios_version,
    }


def profile_payload(profile: BoardProfile | None) -> dict[str, Any] | None:
    if profile is None:
        return None
    kb_rgb = profile.kb_rgb
    return {
        "id": profile.id,
        "products": list(profile.products),
        "notes": profile.notes,
        "kb_rgb": (
            {
                "protocol": kb_rgb.protocol,
                "vid": f"0x{kb_rgb.vid:04x}",
                "pid": f"0x{kb_rgb.pid:04x}",
            }
            if kb_rgb is not None
            else None
        ),
        "suggested_conflicts": list(profile.suggested_conflicts),
    }


def _msi_ec_attributes(snapshot: DeviceSnapshot) -> dict[str, str]:
    return dict(sorted(snapshot.msi_ec.attributes.items()))


# msi-ec 0.19 switched cpu/gpu realtime_fan_speed from percent to RPM.
_MSI_EC_RPM_VERSION = (0, 19)


def _msi_ec_fan_unit(msi_ec: MsiEcInfo) -> str:
    version = re.match(r"(\d+)\.(\d+)", msi_ec.module_version or "")
    if version and (int(version[1]), int(version[2])) >= _MSI_EC_RPM_VERSION:
        return "RPM"
    # Builds between the RPM change and the version bump still report 0.18.
    if any((speed or 0) > 100 for speed in (msi_ec.cpu_fan_speed, msi_ec.gpu_fan_speed)):
        return "RPM"
    return "%"


def status_dict(snapshot: DeviceSnapshot) -> dict[str, Any]:
    temperatures: list[dict[str, Any]] = [
        {
            "chip": reading.chip,
            "label": reading.label,
            "value_c": reading.value_c,
            "source": reading.source,
        }
        for reading in snapshot.hwmon.temperatures
    ]
    fans: list[dict[str, Any]] = [
        {
            "chip": reading.chip,
            "label": reading.label,
            "value": reading.value,
            "unit": reading.unit,
            "source": reading.source,
        }
        for reading in snapshot.hwmon.fans
    ]

    msi_ec = snapshot.msi_ec
    fan_unit = _msi_ec_fan_unit(msi_ec)
    if msi_ec.cpu_temperature_c is not None:
        temperatures.append(
            {
                "chip": "msi_ec",
                "label": "CPU",
                "value_c": msi_ec.cpu_temperature_c,
                "source": "msi_ec/cpu",
            }
        )
    if msi_ec.gpu_temperature_c is not None:
        temperatures.append(
            {
                "chip": "msi_ec",
                "label": "GPU",
                "value_c": msi_ec.gpu_temperature_c,
                "source": "msi_ec/gpu",
            }
        )
    if msi_ec.cpu_fan_speed is not None:
        fans.append(
            {
                "chip": "msi_ec",
                "label": "CPU",
                "value": msi_ec.cpu_fan_speed,
                "unit": fan_unit,
                "source": "msi_ec/cpu",
            }
        )
    if msi_ec.gpu_fan_speed is not None:
        fans.append(
            {
                "chip": "msi_ec",
                "label": "GPU",
                "value": msi_ec.gpu_fan_speed,
                "unit": fan_unit,
                "source": "msi_ec/gpu",
            }
        )

    return {
        "version": __version__,
        "device": device_payload(snapshot.identity),
        "board_profile": snapshot.board_profile.id if snapshot.board_profile else None,
        "kernel_release": snapshot.kernel_release,
        "temperatures": temperatures,
        "fans": fans,
        "batteries": [
            {
                "name": battery.name,
                "capacity_percent": battery.capacity_percent,
                "status": battery.status,
                "charge_limit": battery.charge_limit,
                "charge_start": battery.charge_start,
                "health_percent": battery.health_percent,
            }
            for battery in snapshot.batteries
        ],
        "msi_ec": {
            "present": msi_ec.platform_device_present,
            "attributes": _msi_ec_attributes(snapshot),
        },
    }


def dump_dict(snapshot: DeviceSnapshot) -> dict[str, Any]:
    msi_ec = snapshot.msi_ec
    ec_sys = snapshot.ec_sys
    return {
        "device": device_payload(snapshot.identity),
        "board_profile": profile_payload(snapshot.board_profile),
        "kernel_release": snapshot.kernel_release,
        "msi_ec": {
            "loaded": msi_ec.loaded,
            "listed_in_modules_load": msi_ec.listed_in_modules_load,
            "module_file": (
                msi_ec.module_file.logical_path if msi_ec.module_file is not None else None
            ),
            "module_source": (
                msi_ec.module_file.source if msi_ec.module_file is not None else None
            ),
            "module_version": msi_ec.module_version,
            "platform_device_present": msi_ec.platform_device_present,
            "attributes": _msi_ec_attributes(snapshot),
            "cpu_temperature_c": msi_ec.cpu_temperature_c,
            "cpu_fan_speed": msi_ec.cpu_fan_speed,
            "gpu_temperature_c": msi_ec.gpu_temperature_c,
            "gpu_fan_speed": msi_ec.gpu_fan_speed,
        },
        "ec_sys": {
            "loaded": ec_sys.loaded,
            "write_support": ec_sys.write_support,
            "write_support_configured": ec_sys.write_support_configured,
            "write_support_config_files": list(ec_sys.write_support_config_files),
        },
        "hwmon": {
            "temperatures": [
                {
                    "chip": reading.chip,
                    "label": reading.label,
                    "value_c": reading.value_c,
                    "source": reading.source,
                }
                for reading in snapshot.hwmon.temperatures
            ],
            "fans": [
                {
                    "chip": reading.chip,
                    "label": reading.label,
                    "value": reading.value,
                    "unit": reading.unit,
                    "source": reading.source,
                }
                for reading in snapshot.hwmon.fans
            ],
        },
        "batteries": [
            {
                "name": battery.name,
                "capacity_percent": battery.capacity_percent,
                "status": battery.status,
                "charge_limit": battery.charge_limit,
                "charge_start": battery.charge_start,
                "health_percent": battery.health_percent,
            }
            for battery in snapshot.batteries
        ],
        "leds": [
            {
                "name": led.name,
                "brightness": led.brightness,
                "max_brightness": led.max_brightness,
            }
            for led in snapshot.leds
        ],
        "hidraw": [
            {
                "name": device.name,
                "node": device.node,
                "vid": f"0x{device.vid:04x}" if device.vid is not None else None,
                "pid": f"0x{device.pid:04x}" if device.pid is not None else None,
                "product_name": device.product_name,
                "node_exists": device.node_exists,
                "mode": oct(device.mode) if device.mode is not None else None,
                "world_writable": device.world_writable,
            }
            for device in snapshot.hidraw_devices
        ],
        "tools": [
            {
                "name": tool.name,
                "installed": tool.installed,
                "running": tool.running,
                "binary": tool.binary,
            }
            for tool in snapshot.tools
        ],
        "legacy_udev_rules": [
            {"path": rule.path, "mode_0666": rule.mode_0666}
            for rule in snapshot.legacy_udev_rules
        ],
        "legacy_paths": list(snapshot.legacy_paths),
    }
