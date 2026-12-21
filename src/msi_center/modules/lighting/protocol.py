"""MSI Katana 4-zone keyboard RGB HID protocol (write-only feature reports)."""

from __future__ import annotations

import math
import struct
from collections.abc import Sequence

PROTOCOL_NAME = "msi_4zone_v1"
DEFAULT_VENDOR_ID = 0x1462
DEFAULT_PRODUCT_ID = 0x1601

REPORT_ID_WRITE = 2
REPORT_ID_READ = 1
PACKET_SIZE = 64
HEADER_SIZE = 10  # report id (1) + packet id (1) + effect header (8)
MAX_COLOR_KEYFRAMES = 13  # (64 - 10) // 4

PACKET_SELECT_ZONES = 1
PACKET_SET_EFFECT = 2
PACKET_LOAD_FLASH = 0xB0
PACKET_SAVE_FLASH = 0xA0

EFFECT_DISABLE = 0
EFFECT_STEADY = 1
EFFECT_BREATH = 2
EFFECT_COLOR_CYCLE = 3
EFFECT_COLOR_WAVE = 4

WAVE_RIGHT_TO_LEFT = 0
WAVE_LEFT_TO_RIGHT = 1

EFFECTS: dict[str, int] = {
    "off": EFFECT_DISABLE,
    "steady": EFFECT_STEADY,
    "breathing": EFFECT_BREATH,
    "color_cycle": EFFECT_COLOR_CYCLE,
    "wave": EFFECT_COLOR_WAVE,
}
DIRECTIONS: dict[str, int] = {
    "right_to_left": WAVE_RIGHT_TO_LEFT,
    "left_to_right": WAVE_LEFT_TO_RIGHT,
}

ZONE_ALL = 0b1111
DEFAULT_SPEED_SECONDS = 3.0
DEFAULT_DIRECTION = "left_to_right"


def validate_zone_mask(zone_mask: int) -> int:
    if (
        isinstance(zone_mask, bool)
        or not isinstance(zone_mask, int)
        or not 1 <= zone_mask <= 0xF
    ):
        raise ValueError("zone_mask must be an integer between 1 and 15")
    return zone_mask


def validate_effect(effect: str) -> int:
    if not isinstance(effect, str) or effect not in EFFECTS:
        raise ValueError(f"unknown effect: {effect!r}")
    return EFFECTS[effect]


def validate_direction(direction: str) -> int:
    if not isinstance(direction, str) or direction not in DIRECTIONS:
        raise ValueError(f"unknown wave direction: {direction!r}")
    return DIRECTIONS[direction]


def validate_colors(colors: Sequence[Sequence[int]]) -> list[tuple[int, int, int]]:
    if not isinstance(colors, (list, tuple)) or not colors:
        raise ValueError("colors must be a non-empty list")
    if len(colors) > MAX_COLOR_KEYFRAMES:
        raise ValueError(
            f"at most {MAX_COLOR_KEYFRAMES} colors/keyframes fit in a 64-byte report"
        )
    normalized: list[tuple[int, int, int]] = []
    for color in colors:
        if not isinstance(color, (list, tuple)) or len(color) != 3:
            raise ValueError("each color must be an [r, g, b] triple")
        r, g, b = color
        for channel in (r, g, b):
            if (
                isinstance(channel, bool)
                or not isinstance(channel, int)
                or not 0 <= channel <= 255
            ):
                raise ValueError("color channels must be integers in 0..255")
        normalized.append((int(r), int(g), int(b)))
    return normalized


def validate_speed(speed_seconds: float) -> int:
    if (
        isinstance(speed_seconds, bool)
        or not isinstance(speed_seconds, (int, float))
        or not math.isfinite(speed_seconds)
        or speed_seconds < 0
    ):
        raise ValueError("speed must be a non-negative finite number of seconds")
    value = int(speed_seconds * 100)
    if value > 0xFFFF:
        raise ValueError("speed is too large for the protocol")
    return value


def _pad(packet: bytes) -> bytes:
    if len(packet) > PACKET_SIZE:
        raise ValueError(f"packet is too large: {len(packet)} > {PACKET_SIZE}")
    return packet.ljust(PACKET_SIZE, b"\x00")


def build_select_zones_packet(zone_mask: int) -> bytes:
    mask = validate_zone_mask(zone_mask)
    return _pad(bytes([REPORT_ID_WRITE, PACKET_SELECT_ZONES, mask]))


def build_set_effect_packet(
    effect: str,
    colors: Sequence[Sequence[int]],
    speed_seconds: float = DEFAULT_SPEED_SECONDS,
    direction: str = DEFAULT_DIRECTION,
) -> bytes:
    effect_value = validate_effect(effect)
    color_list = validate_colors(colors)
    speed_value = validate_speed(speed_seconds)
    direction_value = validate_direction(direction)

    payload = bytearray([REPORT_ID_WRITE, PACKET_SET_EFFECT, effect_value])
    payload.extend(struct.pack("<H", speed_value))
    payload.extend((0, 0, 15, 1))
    payload.append(direction_value)

    count = len(color_list)
    for index, (red, green, blue) in enumerate(color_list):
        if count == 1:
            time_value = 0
        else:
            time_value = int((index * 100) / (count - 1))
        if index == count - 1:
            time_value = 100
        payload.extend((time_value, red, green, blue))

    return _pad(bytes(payload))


def build_save_flash_packet() -> bytes:
    return _pad(bytes([REPORT_ID_WRITE, PACKET_SAVE_FLASH]))


def build_load_flash_packet() -> bytes:
    return _pad(bytes([REPORT_ID_WRITE, PACKET_LOAD_FLASH]))
