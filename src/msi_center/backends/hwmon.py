"""hwmon telemetry backend (temperatures and fan speeds)."""

from __future__ import annotations

import re

from msi_center.backends.host import HostSystem
from msi_center.core.models import FanReading, HwmonReadings, TemperatureReading

_TEMP_INPUT = re.compile(r"^temp(\d+)_input$")
_FAN_INPUT = re.compile(r"^fan(\d+)_input$")
_HWMON_DIR = re.compile(r"^hwmon(\d+)$")
_SENSOR_INPUT = re.compile(r"^(?:temp|fan)(\d+)_input$")


def _hwmon_sort_key(name: str) -> tuple[int, str]:
    match = _HWMON_DIR.match(name)
    return (int(match.group(1)) if match else -1, name)


def _item_sort_key(name: str) -> tuple[int, int, str]:
    match = _SENSOR_INPUT.match(name)
    if match:
        return (0, int(match.group(1)), name)
    return (1, 0, name)


def read_hwmon(host: HostSystem) -> HwmonReadings:
    temperatures: list[TemperatureReading] = []
    fans: list[FanReading] = []
    base = "/sys/class/hwmon"

    for dirname in sorted(host.listdir(base), key=_hwmon_sort_key):
        if not _HWMON_DIR.match(dirname):
            continue
        hwmon_path = f"{base}/{dirname}"
        if not host.is_dir(hwmon_path):
            continue
        chip = host.read_text(f"{hwmon_path}/name") or dirname
        for item in sorted(host.listdir(hwmon_path), key=_item_sort_key):
            temp_match = _TEMP_INPUT.match(item)
            if temp_match:
                raw = host.read_int(f"{hwmon_path}/{item}")
                if raw is None:
                    continue
                index = temp_match.group(1)
                label = host.read_text(f"{hwmon_path}/temp{index}_label") or f"temp{index}"
                temperatures.append(
                    TemperatureReading(
                        chip=chip,
                        label=label,
                        value_c=round(raw / 1000),
                        source=f"{dirname}/temp{index}",
                    )
                )
                continue

            fan_match = _FAN_INPUT.match(item)
            if fan_match:
                raw = host.read_int(f"{hwmon_path}/{item}")
                if raw is None:
                    continue
                index = fan_match.group(1)
                label = host.read_text(f"{hwmon_path}/fan{index}_label") or f"fan{index}"
                fans.append(
                    FanReading(
                        chip=chip,
                        label=label,
                        value=raw,
                        unit="RPM",
                        source=f"{dirname}/fan{index}",
                    )
                )

    return HwmonReadings(temperatures=tuple(temperatures), fans=tuple(fans))
