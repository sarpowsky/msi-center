"""LED subsystem backend."""

from __future__ import annotations

import re

from msi_center.backends.host import HostSystem
from msi_center.core.errors import BackendError
from msi_center.core.models import LedInfo

_LEDS_BASE = "/sys/class/leds"
_LED_NAME = re.compile(r"[A-Za-z0-9_:-]+\Z")


def validate_led_name(name: str) -> str:
    if not isinstance(name, str) or _LED_NAME.fullmatch(name) is None:
        raise ValueError(f"invalid LED name: {name!r}")
    return name


def read_led_brightness(host: HostSystem, name: str) -> int | None:
    return host.read_int(f"{_LEDS_BASE}/{validate_led_name(name)}/brightness")


def write_led_brightness(
    host: HostSystem, name: str, value: int, max_brightness: int
) -> None:
    validated_name = validate_led_name(name)
    if (
        isinstance(max_brightness, bool)
        or not isinstance(max_brightness, int)
        or max_brightness < 0
    ):
        raise ValueError(f"invalid max_brightness: {max_brightness!r}")
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not 0 <= value <= max_brightness
    ):
        raise ValueError(
            f"LED brightness must be an integer 0..{max_brightness}: {value!r}"
        )
    try:
        host.write_text(
            f"{_LEDS_BASE}/{validated_name}/brightness", f"{value}\n"
        )
    except OSError as exc:
        raise BackendError(f"LED brightness write failed for {validated_name}: {exc}") from exc


def read_leds(host: HostSystem) -> tuple[LedInfo, ...]:
    leds: list[LedInfo] = []
    for name in host.listdir(_LEDS_BASE):
        prefix = f"{_LEDS_BASE}/{name}"
        if not host.is_dir(prefix):
            continue
        brightness = host.read_int(f"{prefix}/brightness")
        if brightness is None:
            continue
        leds.append(
            LedInfo(
                name=name,
                brightness=brightness,
                max_brightness=host.read_int(f"{prefix}/max_brightness"),
            )
        )
    return tuple(leds)
