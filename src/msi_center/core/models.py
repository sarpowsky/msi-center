"""Immutable data models shared by backends, snapshot collection and reports."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class DmiIdentity:
    sys_vendor: str | None
    product_name: str | None
    product_version: str | None
    board_name: str | None
    bios_version: str | None


@dataclass(frozen=True)
class KeyboardRgbProfile:
    protocol: str
    vid: int
    pid: int


@dataclass(frozen=True)
class FanCurveProfile:
    mode_register: int
    auto_value: int
    manual_value: int
    curve_register: int
    max_points: int
    temp_min: int = 30
    temp_max: int = 100
    min_top_fan: int = 70
    bios_versions: tuple[str, ...] = ()
    ec_fw_versions: tuple[str, ...] = ()


@dataclass(frozen=True)
class BoardProfile:
    id: str
    products: tuple[str, ...]
    notes: str
    kb_rgb: KeyboardRgbProfile | None = None
    suggested_conflicts: tuple[str, ...] = ()
    fan_curve: FanCurveProfile | None = None


@dataclass(frozen=True)
class ModuleFile:
    logical_path: str
    source: str  # "dkms" or "in_tree"


@dataclass(frozen=True)
class MsiEcInfo:
    loaded: bool
    listed_in_modules_load: bool
    module_file: ModuleFile | None
    module_version: str | None
    platform_device_present: bool
    attributes: dict[str, str] = field(default_factory=dict)
    cpu_temperature_c: int | None = None
    cpu_fan_speed: int | None = None
    gpu_temperature_c: int | None = None
    gpu_fan_speed: int | None = None


@dataclass(frozen=True)
class EcSysInfo:
    loaded: bool
    write_support: bool | None
    write_support_configured: bool
    write_support_config_files: tuple[str, ...] = ()


@dataclass(frozen=True)
class TemperatureReading:
    chip: str
    label: str
    value_c: int
    source: str


@dataclass(frozen=True)
class FanReading:
    chip: str
    label: str
    value: int
    unit: str
    source: str


@dataclass(frozen=True)
class HwmonReadings:
    temperatures: tuple[TemperatureReading, ...]
    fans: tuple[FanReading, ...]


@dataclass(frozen=True)
class BatteryInfo:
    name: str
    capacity_percent: int | None
    status: str | None
    charge_limit: int | None
    charge_start: int | None
    health_percent: int | None = None


@dataclass(frozen=True)
class LedInfo:
    name: str
    brightness: int | None
    max_brightness: int | None


@dataclass(frozen=True)
class HidrawDevice:
    name: str
    node: str
    vid: int | None
    pid: int | None
    product_name: str | None
    node_exists: bool
    mode: int | None
    world_writable: bool


@dataclass(frozen=True)
class ToolStatus:
    name: str
    installed: bool
    running: bool
    binary: str | None


@dataclass(frozen=True)
class LegacyUdevRule:
    path: str
    mode_0666: bool
