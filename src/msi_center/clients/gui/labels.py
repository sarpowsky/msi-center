"""User-facing wording and sensor grouping for daemon payloads (no Qt imports).

Daemon identifiers stay available: unknown values fall back to a readable form of the raw
name, and every sensor keeps its source path.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from msi_center.clients.gui.activity import Gpu

_CHOICES: dict[str, dict[str, tuple[str, str]]] = {
    "shift_mode": {
        "eco": ("Eco", "Lowest power use. Cooler and quieter, slower under load."),
        "comfort": ("Comfort", "Everyday balance of speed, heat and noise."),
        "sport": ("Sport", "More power under load, with more heat and noise."),
        "turbo": ("Turbo", "Highest power limits. Hot and loud under load."),
    },
    "fan_mode": {
        "auto": ("Auto", "The laptop sets fan speed from temperature."),
        "silent": ("Silent", "Keeps the fans slower. Performance may drop when hot."),
        "basic": ("Basic", "Fixed fan behaviour set by the firmware."),
        "advanced": ("Advanced", "Uses the fan curve stored in the firmware."),
    },
}

# Name and help; ``None`` keeps the daemon's description.
_SETTINGS: dict[str, tuple[str, str | None]] = {
    "shift_mode": ("Performance mode", ""),
    "fan_mode": ("Fan mode", ""),
    "cooler_boost": ("Cooler Boost", "Runs the fans at full speed. Loud."),
    "charge_limit": ("Charge limit", "Or set an exact level."),
    "super_battery": (
        "Super Battery",
        "Saves power. Overrides the performance mode while it is on.",
    ),
    "webcam": ("Webcam", "Turns the built-in camera on or off."),
    "webcam_block": ("Block webcam", "Blocks the camera in firmware."),
    "usb_power_share": ("USB power share", "Charges USB devices while the laptop is off."),
    "fn_key": ("Fn key side", ""),
    "win_key": ("Windows key side", ""),
    "keyboard_backlight": ("Keyboard brightness", ""),
    "effect": ("Effect", ""),
    "colors": ("Colors", ""),
    "speed": ("Cycle time", ""),
    "direction": ("Direction", ""),
    "mode": (
        "Fan control",
        "Auto uses the laptop's own cooling. Custom uses the points below.",
    ),
    "curve": ("Curve points", None),
}

_REASONS: dict[str, tuple[str, str]] = {
    "experimental_disabled": (
        "Custom fan curves are turned off",
        "They are experimental. An administrator can turn them on with "
        "fan_curves = true under [experimental] in /etc/msi-center/config.toml, "
        "then restart msi-centered.",
    ),
    "fan_curve_profile_missing": (
        "No verified fan curve for this laptop",
        "Fan curves only work on boards with tested settings.",
    ),
    "fan_curve_profile_invalid": (
        "The fan curve data for this laptop is not valid",
        "Fan curves stay off until the board profile is fixed.",
    ),
    "fan_curve_firmware_mismatch": (
        "Fan curves are not tested with this BIOS version",
        "They stay off to protect the hardware.",
    ),
    "ec_sys_not_loaded": (
        "The ec_sys kernel module is not loaded",
        "Custom fan curves need it.",
    ),
    "ec_sys_write_support_disabled": (
        "The ec_sys kernel module is read-only",
        "Custom fan curves need ec_sys with write support.",
    ),
    "ec_sys_io_missing": (
        "The embedded controller interface is missing",
        "Custom fan curves need the ec_sys debug interface.",
    ),
    "msi_ec_unsupported_firmware": (
        "The msi-ec driver does not support this firmware",
        "Update the driver, then restart msi-centered.",
    ),
    "msi_ec_missing": (
        "The msi-ec driver is not installed",
        "Install msi-ec, load it, then restart msi-centered.",
    ),
    "msi_ec_not_loaded": (
        "The msi-ec driver is not loaded",
        "Load it with: sudo modprobe msi-ec",
    ),
    "msi_ec_no_device": (
        "The msi-ec driver found no supported device",
        "This laptop may need a newer driver version.",
    ),
    "msi_ec_attributes_missing": (
        "The msi-ec driver does not offer these controls here",
        "The laptop or driver version may not support them.",
    ),
    "permission_denied": (
        "The service cannot access the hardware",
        "Check the msi-centered service log.",
    ),
    "battery_missing": ("No battery found", ""),
    "charge_threshold_unsupported": (
        "This battery does not support a charge limit",
        "",
    ),
    "hid_controller_node_missing": (
        "The keyboard's lighting controller cannot be opened",
        "The keyboard was found, but its device node is missing.",
    ),
    "hid_controller_missing": (
        "No supported RGB keyboard found",
        "The keyboard's lighting controller did not show up.",
    ),
    "telemetry_unavailable": (
        "No sensor readings available",
        "The service is running but found no sensors.",
    ),
}


def humanize(name: str) -> str:
    text = name.replace("_", " ").replace("-", " ").strip()
    return text[:1].upper() + text[1:] if text else name


def choice_label(key: str, value: Any) -> str:
    known = _CHOICES.get(key, {}).get(str(value))
    return known[0] if known else humanize(str(value))


def choice_help(key: str, value: Any) -> str:
    known = _CHOICES.get(key, {}).get(str(value))
    return known[1] if known else ""


def change_text(key: str, value: Any) -> str:
    """A few words for a setting that just changed, as a mark on the history."""
    if isinstance(value, bool):
        return f"{setting_label({'key': key})} {'on' if value else 'off'}"
    label = choice_label(key, value)
    return f"{label} fans" if key == "fan_mode" else label


def setting_label(spec: Mapping[str, Any]) -> str:
    key = str(spec.get("key"))
    known = _SETTINGS.get(key)
    return known[0] if known else str(spec.get("label") or humanize(key))


def setting_help(spec: Mapping[str, Any]) -> str:
    known = _SETTINGS.get(str(spec.get("key")))
    if known is not None and known[1] is not None:
        return known[1]
    return str(spec.get("description") or "")


def value_text(key: str, value: Any) -> str:
    if value is True:
        return "On"
    if value is False:
        return "Off"
    if value is None:
        return "Unknown"
    if key == "charge_limit":
        return f"{value}%"
    if key == "colors" and isinstance(value, list):
        return ", ".join(
            "#" + "".join(f"{int(part):02x}" for part in color)
            for color in value
            if isinstance(color, (list, tuple))
        )
    if isinstance(value, (list, tuple)):
        return ", ".join(
            ":".join(str(part) for part in item)
            if isinstance(item, (list, tuple))
            else str(item)
            for item in value
        )
    return choice_label(key, value) if isinstance(value, str) else str(value)


_MODULES = {
    "performance": "Performance",
    "battery": "Battery",
    "lighting": "Lighting",
    "system_controls": "System Controls",
    "fan_thermal": "Fan & Thermal",
}


def profile_lines(modules: Any) -> list[tuple[str, str]]:
    """``(module, settings)`` pairs that say what applying a profile changes."""
    if not isinstance(modules, Mapping):
        return []
    lines = []
    for module, settings in modules.items():
        if not isinstance(settings, Mapping) or not settings:
            continue
        parts = []
        for key, value in settings.items():
            if key == "zone_mask" and isinstance(value, int):
                zones = [str(zone + 1) for zone in range(4) if value & (1 << zone)]
                parts.append("Zones: " + ("all" if len(zones) == 4 else ", ".join(zones)))
                continue
            text = f"{value} s" if key == "speed" else value_text(str(key), value)
            parts.append(f"{setting_label({'key': key})}: {text}")
        lines.append((_MODULES.get(str(module), humanize(str(module))), ", ".join(parts)))
    return lines


def reason_text(reason: str | None) -> tuple[str, str]:
    """Return ``(what is wrong, what to do)`` for an unavailable-module reason."""
    if not reason:
        return ("Not available on this laptop", "")
    return _REASONS.get(reason, (humanize(reason), ""))


def reason_sentence(reason: str | None) -> str:
    headline, help_text = reason_text(reason)
    return f"{headline}. {help_text}".strip()


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


@dataclass(frozen=True)
class Sensor:
    name: str
    value: float | None
    unit: str
    source: str

    @property
    def text(self) -> str:
        if self.value is None:
            return "No reading"
        return f"{self.value:.0f} {self.unit}"


@dataclass(frozen=True)
class SensorGroup:
    title: str
    sensors: list[Sensor] = field(default_factory=list)


_CPU_CHIPS = ("coretemp", "k10temp", "zenpower")
_CPU_MAIN = ("Package id 0", "Tctl", "Tdie")
_GPU_CHIPS = ("amdgpu", "nouveau")


def _items(state: Mapping[str, Any], key: str) -> list[dict[str, Any]]:
    raw = state.get(key)
    return [item for item in raw if isinstance(item, dict)] if isinstance(raw, list) else []


def _find_temperature(
    state: Mapping[str, Any], chips: tuple[str, ...], labels: tuple[str, ...]
) -> float | None:
    for item in _items(state, "temperatures"):
        if item.get("chip") in chips and (not labels or item.get("label") in labels):
            value = _number(item.get("value_c"))
            if value is not None and value > 0:
                return value
    return None


def cpu_temperature(state: Mapping[str, Any]) -> float | None:
    """The CPU package sensor; msi-ec's copy is only the fallback."""
    value = _find_temperature(state, _CPU_CHIPS, _CPU_MAIN)
    if value is None:
        value = _find_temperature(state, ("msi_ec",), ("CPU",))
    return value if value is not None else _find_temperature(state, _CPU_CHIPS, ())


def gpu_temperature(state: Mapping[str, Any]) -> float | None:
    """The GPU sensor. A 0 reading means the GPU is powered down, not freezing."""
    value = _find_temperature(state, ("msi_ec",), ("GPU",))
    return value if value is not None else _find_temperature(state, _GPU_CHIPS, ())


def memory_temperature(state: Mapping[str, Any]) -> float | None:
    """The warmest memory module."""
    return _warmest(state, ("spd5118", "jc42"), "")


def memory_modules(state: Mapping[str, Any]) -> int:
    """One or two modules, as many as report a temperature; two when none does."""
    chips = {"spd5118", "jc42"}
    count = sum(item.get("chip") in chips for item in _items(state, "temperatures"))
    return min(count, 2) or 2


def storage_temperature(state: Mapping[str, Any]) -> float | None:
    """The warmest drive."""
    return _warmest(state, ("nvme",), "Composite")


def _warmest(state: Mapping[str, Any], chips: tuple[str, ...], label: str) -> float | None:
    values = [
        _number(item.get("value_c"))
        for item in _items(state, "temperatures")
        if str(item.get("chip")).startswith(chips)
        and (not label or item.get("label") == label)
    ]
    return max((value for value in values if value is not None), default=None)


def size_text(used: float, total: float, *, memory: bool = False) -> str:
    """``312 of 860 GB``. Drives are sold in powers of 1000, memory in powers of 1024."""
    scale, unit = (1e12, "TB") if total >= 1e12 else (1e9, "GB")
    if memory:
        scale, unit = 2.0**30, "GiB"

    def short(value: float) -> str:
        number = value / scale
        return f"{number:.0f}" if number >= 100 else f"{number:.1f}".removesuffix(".0")

    return f"{short(used)} of {short(total)} {unit}"


def usage_line(size: str, celsius: float | None, percent: float) -> str:
    text = size if celsius is None else f"{size}, {celsius:.0f}\u00a0°C"
    return f"Almost full, {text}" if percent >= 90 else text


def gpu_line(gpu: Gpu) -> str:
    if not gpu.awake:
        return "The NVIDIA GPU is asleep to save power."
    if gpu.on_battery:
        text = "The NVIDIA GPU is awake and using battery."
        return f"{text} Open in {', '.join(gpu.users)}." if gpu.users else text
    name = gpu.name.removeprefix("NVIDIA ").removeprefix("GeForce ")
    parts = []
    if gpu.memory_used is not None and gpu.memory_total:
        parts.append(f"{size_text(gpu.memory_used, gpu.memory_total, memory=True)} memory")
    if gpu.watts is not None:
        parts.append(f"{gpu.watts:.0f}\u00a0W")
    return ": ".join(filter(None, (name.removesuffix(" Laptop GPU"), ", ".join(parts))))


def _fan_name(label: str) -> str:
    return f"Fan {label[3:]}" if label.startswith("fan") else f"{label} fan"


def main_fans(state: Mapping[str, Any]) -> list[Sensor]:
    """The fans worth a glance, each physical fan once.

    msi-ec and ``msi_wmi_platform`` report the same fans. msi-ec knows which one cools the
    CPU, so it wins when it gives RPM. ``msi_wmi_platform`` always has four channels, and
    the third and fourth stay at 0 on laptops with two fans.
    """
    fans = _items(state, "fans")
    rpm = [item for item in fans if item.get("unit") == "RPM"] or fans
    named = [item for item in rpm if item.get("chip") == "msi_ec"]
    others = [item for item in rpm if item.get("chip") != "msi_ec"]
    named_work = any(_number(item.get("value")) for item in named)
    others_work = any(_number(item.get("value")) for item in others)
    if named and (named_work or not others_work):
        chosen = named
    else:
        chosen = [
            item for index, item in enumerate(others) if index < 2 or _number(item.get("value"))
        ]
    return [
        Sensor(
            _fan_name(str(item.get("label"))),
            _number(item.get("value")),
            str(item.get("unit") or ""),
            str(item.get("source") or ""),
        )
        for item in chosen
    ]


def _group_title(chip: str) -> str:
    if chip in _CPU_CHIPS:
        return "Processor"
    if chip in _GPU_CHIPS:
        return "Graphics"
    if chip.startswith("nvme"):
        return "Storage"
    if chip in {"spd5118", "jc42"}:
        return "Memory"
    if chip.startswith(("iwlwifi", "mt7", "ath")):
        return "Wi-Fi"
    if chip == "acpitz":
        return "Mainboard"
    if chip == "msi_ec":
        return "Embedded controller"
    return chip


_GROUP_ORDER = ("Processor", "Graphics", "Storage", "Memory", "Wi-Fi", "Mainboard")


def _sensor_name(group: str, label: str) -> str:
    if label.startswith("Package id"):
        return "Package"
    if label == "Composite":
        return "Drive"
    if label.startswith("temp") and label[4:].isdigit():
        return "Module" if group == "Memory" else "Temperature"
    return label


def sensor_groups(state: Mapping[str, Any]) -> list[SensorGroup]:
    """Every reading the daemon reports, grouped by the part it belongs to."""
    groups: dict[str, list[Sensor]] = {}
    for item in _items(state, "temperatures"):
        title = _group_title(str(item.get("chip")))
        groups.setdefault(title, []).append(
            Sensor(
                _sensor_name(title, str(item.get("label"))),
                _number(item.get("value_c")),
                "°C",
                f"{item.get('chip')}/{item.get('label')} ({item.get('source')})",
            )
        )
    for title, sensors in groups.items():
        names = [sensor.name for sensor in sensors]
        if len(set(names)) == len(names):
            continue
        groups[title] = [
            Sensor(f"{s.name} {index}", s.value, s.unit, s.source)
            if names.count(s.name) > 1
            else s
            for index, s in enumerate(sensors, start=1)
        ]
    fans = []
    for item in _items(state, "fans"):
        label = str(item.get("label"))
        fans.append(
            Sensor(
                _fan_name(label),
                _number(item.get("value")),
                str(item.get("unit") or ""),
                f"{item.get('chip')}/{label}",
            )
        )
    if fans:
        groups["Fans"] = fans
    ordered = [title for title in _GROUP_ORDER if title in groups]
    ordered += [title for title in groups if title not in ordered]
    return [SensorGroup(title, groups[title]) for title in ordered]


def percent_text(value: Any) -> str:
    number = _number(value)
    return "No reading" if number is None else f"{number:.0f}%"


def battery_line(item: Mapping[str, Any]) -> str:
    """Describe what the battery is doing, e.g. ``Charging, stops at 80%``."""
    status = str(item.get("status") or "Status unknown").strip()
    limit = _number(item.get("charge_limit"))
    if limit is None or limit >= 100:
        return status
    if status.lower() == "not charging":
        return f"Not charging, limit is {limit:.0f}%"
    if status.lower() == "charging":
        return f"Charging, stops at {limit:.0f}%"
    return f"{status}, limit is {limit:.0f}%"
