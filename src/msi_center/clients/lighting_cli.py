"""CLI helpers for the lighting module (run through the msi-centered daemon)."""

from __future__ import annotations

import argparse
import copy
import json
from typing import Any

from msi_center.clients.dbus_client import DaemonClient
from msi_center.core.errors import ValidationError

LIGHTING_PRESET_ORDER = ("all-red", "all-green", "all-blue", "all-white", "rainbow")
LIGHTING_PRESETS: dict[str, dict[str, Any]] = {
    "all-red": {"effect": "steady", "colors": [[255, 0, 0]]},
    "all-green": {"effect": "steady", "colors": [[0, 255, 0]]},
    "all-blue": {"effect": "steady", "colors": [[0, 0, 255]]},
    "all-white": {"effect": "steady", "colors": [[255, 255, 255]]},
    "rainbow": {
        "effect": "steady",
        "colors": [[255, 0, 0], [255, 165, 0], [0, 255, 0], [0, 0, 255]],
        "zone_mask": 0b1111,
    },
}
LIGHTING_EFFECT_CHOICES = ("steady", "breathing", "color_cycle", "wave", "off")
LIGHTING_DIRECTION_CHOICES = ("left_to_right", "right_to_left")


def parse_hex_color(value: str) -> list[int]:
    text = value.strip()
    if text.startswith("#"):
        text = text[1:]
    if len(text) != 6 or any(char not in "0123456789abcdefABCDEF" for char in text):
        raise ValidationError(f"invalid color {value!r}; expected RRGGBB or #RRGGBB")
    return [int(text[index : index + 2], 16) for index in (0, 2, 4)]


def parse_zone_mask(value: str) -> int:
    raw = value.strip().lower()
    if not raw:
        raise ValidationError("zone selection must not be empty")
    if raw == "all":
        return 0b1111
    mask = 0
    for token in raw.split(","):
        token = token.strip()
        if not token or not token.isdigit():
            raise ValidationError(f"invalid zone selection: {value!r}")
        number = int(token)
        if not 1 <= number <= 4:
            raise ValidationError(f"zone numbers must be between 1 and 4: {value!r}")
        mask |= 1 << (number - 1)
    if mask == 0:
        raise ValidationError(f"invalid zone selection: {value!r}")
    return mask


def format_color(color: Any) -> str:
    if not isinstance(color, (list, tuple)) or len(color) != 3:
        raise ValidationError(f"invalid color value: {color!r}")
    red, green, blue = color
    return f"#{int(red):02x}{int(green):02x}{int(blue):02x}"


def build_lighting_patch(args: argparse.Namespace) -> dict[str, Any]:
    patch: dict[str, Any] = {}
    preset = getattr(args, "preset", None)
    if preset is not None:
        patch.update(copy.deepcopy(LIGHTING_PRESETS[preset]))
    effect = getattr(args, "effect", None)
    if effect is not None:
        patch["effect"] = effect
    colors = getattr(args, "colors", None)
    if colors is not None:
        patch["colors"] = [parse_hex_color(color) for color in colors]
    speed = getattr(args, "speed", None)
    if speed is not None:
        patch["speed"] = speed
    direction = getattr(args, "direction", None)
    if direction is not None:
        patch["direction"] = direction
    zones = getattr(args, "zones", None)
    if zones is not None:
        patch["zone_mask"] = parse_zone_mask(zones)
    if not patch:
        raise ValidationError("no lighting changes specified")
    return patch


def render_lighting_state(state: dict[str, Any]) -> str:
    known = bool(state.get("known"))
    settings = state.get("settings")
    lines = ["Lighting state:"]
    if known and isinstance(settings, dict):
        lines.append(
            "  known: yes (cached last successful write; unverified — write-only HID)"
        )
        lines.append(f"  effect: {settings.get('effect')}")
        colors = settings.get("colors", [])
        if isinstance(colors, list) and colors:
            lines.append("  colors: " + ", ".join(format_color(color) for color in colors))
        lines.append(f"  speed: {settings.get('speed')} s")
        lines.append(f"  direction: {settings.get('direction')}")
        lines.append(f"  zone_mask: {settings.get('zone_mask')}")
    else:
        lines.append("  known: no (lighting state is unknown until a setting is applied)")
    return "\n".join(lines)


async def _apply_and_print(patch: dict[str, Any], save: bool, json_output: bool) -> int:
    client = await DaemonClient.connect()
    try:
        result = await client.apply("lighting", patch, {"save": save})
        state = await client.get_state("lighting")
    finally:
        await client.close()
    if json_output:
        payload = {"result": result, "state": state}
        print(json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True))
    else:
        print(
            f"Applied lighting settings (save_to_flash={save}); "
            f"verification={result.get('verification')}"
        )
        print(render_lighting_state(state))
    return 0


async def run_lighting_command(args: argparse.Namespace) -> int:
    subcommand = args.lighting_command
    if subcommand == "presets":
        if args.json:
            print(json.dumps(LIGHTING_PRESETS, indent=2, ensure_ascii=False, sort_keys=True))
        else:
            for name in LIGHTING_PRESET_ORDER:
                colors = ", ".join(
                    format_color(color) for color in LIGHTING_PRESETS[name]["colors"]
                )
                print(f"{name}: {colors}")
        return 0

    if subcommand == "get":
        client = await DaemonClient.connect()
        try:
            state = await client.get_state("lighting")
        finally:
            await client.close()
        if args.json:
            print(json.dumps(state, indent=2, ensure_ascii=False, sort_keys=True))
        else:
            print(render_lighting_state(state))
        return 0

    if subcommand == "set":
        patch = build_lighting_patch(args)
        return await _apply_and_print(patch, bool(args.save), bool(args.json))

    if subcommand == "off":
        patch = {"effect": "off", "zone_mask": 0b1111}
        return await _apply_and_print(patch, bool(args.save), bool(args.json))

    raise ValidationError(f"unknown lighting command: {subcommand}")
