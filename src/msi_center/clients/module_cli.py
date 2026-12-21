"""Schema-driven CLI commands for generic module inspection/configuration."""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections.abc import Sequence
from typing import Any

from msi_center.clients.dbus_client import DaemonClient
from msi_center.core.errors import UnavailableError, ValidationError

_TRUE = {"true", "on", "yes", "1"}
_FALSE = {"false", "off", "no", "0"}


def _parse_bool(raw: str, key: str) -> bool:
    token = raw.strip().lower()
    if token in _TRUE:
        return True
    if token in _FALSE:
        return False
    raise ValidationError(f"{key} must be a boolean (true/false/on/off)")


def _parse_int(raw: str, key: str) -> int:
    text = raw.strip()
    try:
        return int(text)
    except ValueError as exc:
        raise ValidationError(f"{key} must be an integer") from exc


def _parse_duration(raw: str, key: str) -> float:
    text = raw.strip()
    try:
        value = float(text)
    except ValueError as exc:
        raise ValidationError(f"{key} must be a number") from exc
    if not math.isfinite(value):
        raise ValidationError(f"{key} must be a finite number")
    return value


def parse_curve(raw: str, key: str) -> list[list[int]]:
    points: list[list[int]] = []
    for token in raw.split(","):
        piece = token.strip()
        if not piece:
            raise ValidationError(f"{key} contains an empty curve point")
        if ":" not in piece:
            raise ValidationError(
                f"{key} points must use TEMP:FAN format, got {piece!r}"
            )
        temp_text, fan_text = piece.split(":", 1)
        try:
            temperature = int(temp_text.strip())
            fan = int(fan_text.strip())
        except ValueError as exc:
            raise ValidationError(
                f"{key} points must contain integers (TEMP:FAN)"
            ) from exc
        points.append([temperature, fan])
    if not points:
        raise ValidationError(f"{key} must contain at least one curve point")
    return points


def build_module_patch(
    assignments: Sequence[str],
    schema: dict[str, Any],
) -> dict[str, Any]:
    specs = {
        str(item.get("key")): item
        for item in schema.get("settings", [])
        if isinstance(item, dict) and item.get("key")
    }
    patch: dict[str, Any] = {}
    for assignment in assignments:
        if "=" not in assignment:
            raise ValidationError(f"invalid assignment {assignment!r}; expected KEY=VALUE")
        key, raw = assignment.split("=", 1)
        key = key.strip()
        if not key:
            raise ValidationError(f"invalid assignment {assignment!r}; expected KEY=VALUE")
        spec = specs.get(key)
        if spec is None:
            raise ValidationError(f"unknown setting for this module: {key}")
        kind = str(spec.get("kind"))
        if kind == "bool":
            patch[key] = _parse_bool(raw, key)
        elif kind == "enum":
            value = raw.strip()
            choices = list(spec.get("choices", []))
            if value not in choices:
                raise ValidationError(
                    f"{key} must be one of: {', '.join(str(c) for c in choices)}"
                )
            patch[key] = value
        elif kind in {"int", "range"}:
            patch[key] = _parse_int(raw, key)
        elif kind == "duration":
            patch[key] = _parse_duration(raw, key)
        elif kind == "list":
            patch[key] = [item.strip() for item in raw.split(",") if item.strip()]
        elif kind == "curve":
            patch[key] = parse_curve(raw, key)
        else:
            raise ValidationError(f"setting kind {kind!r} is not supported by module CLI")
    return patch


def render_module_list(modules: list[dict[str, Any]]) -> str:
    lines = ["Modules:"]
    for module in modules:
        reason = module.get("reason")
        suffix = f" ({reason})" if reason else ""
        lines.append(
            f"  {module.get('id')}: {module.get('title')} - "
            f"{module.get('status')}{suffix}"
        )
    if len(modules) == 0:
        lines.append("  (none)")
    return "\n".join(lines)


def render_module_schema(module: str, schema: dict[str, Any]) -> str:
    lines = [f"Schema for {module}:"]
    settings = schema.get("settings", [])
    if not settings:
        lines.append("  (no configurable settings)")
    for item in settings:
        key = item.get("key")
        kind = item.get("kind")
        extras: list[str] = []
        if item.get("choices"):
            extras.append("choices: " + ", ".join(str(c) for c in item["choices"]))
        if item.get("min_value") is not None or item.get("max_value") is not None:
            extras.append(
                f"range: {item.get('min_value')}..{item.get('max_value')}"
            )
        if item.get("unit"):
            extras.append(f"unit: {item['unit']}")
        if item.get("persist"):
            extras.append(f"persist: {item['persist']}")
        if item.get("risk") == "experimental":
            extras.append("risk: experimental")
        suffix = f" [{'; '.join(extras)}]" if extras else ""
        lines.append(f"  {key} ({kind}): {item.get('label', '')}{suffix}")
    return "\n".join(lines)


def _render_lines(value: Any, indent: int) -> list[str]:
    pad = " " * indent
    lines: list[str] = []
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, (dict, list)):
                lines.append(f"{pad}{key}:")
                lines.extend(_render_lines(item, indent + 2))
            else:
                lines.append(f"{pad}{key}: {_format_scalar(item)}")
    elif isinstance(value, list):
        if not value:
            lines.append(f"{pad}(none)")
        for index, item in enumerate(value):
            if isinstance(item, dict):
                lines.append(f"{pad}- #{index + 1}")
                lines.extend(_render_lines(item, indent + 2))
            else:
                lines.append(f"{pad}- {_format_scalar(item)}")
    else:
        lines.append(f"{pad}{_format_scalar(value)}")
    return lines


def _format_scalar(value: Any) -> str:
    if value is True:
        return "true"
    if value is False:
        return "false"
    if value is None:
        return "n/a"
    return str(value)


def render_module_state(module: str, state: dict[str, Any]) -> str:
    title = module[:1].upper() + module[1:]
    lines = [f"{title} state:"]
    lines.extend(_render_lines(state, 2))
    return "\n".join(lines)


async def run_module_command(args: argparse.Namespace) -> int:
    subcommand = args.module_command
    client = await DaemonClient.connect()
    try:
        if subcommand == "list":
            modules = await client.list_modules()
            if args.json:
                print(json.dumps(modules, indent=2, ensure_ascii=False, sort_keys=True))
            else:
                print(render_module_list(modules))
            return 0
        if subcommand == "schema":
            schema = await client.get_schema(args.module)
            if args.json:
                print(json.dumps(schema, indent=2, ensure_ascii=False, sort_keys=True))
            else:
                print(render_module_schema(args.module, schema))
            return 0
        if subcommand == "state":
            state = await client.get_state(args.module)
            if args.json:
                print(json.dumps(state, indent=2, ensure_ascii=False, sort_keys=True))
            else:
                print(render_module_state(args.module, state))
            return 0
        if subcommand == "set":
            modules = await client.list_modules()
            info = next(
                (item for item in modules if item.get("id") == args.module),
                None,
            )
            if info is None:
                raise UnavailableError(f"unknown module: {args.module}")
            if info.get("status") == "unavailable":
                reason = info.get("reason")
                raise UnavailableError(
                    f"module {args.module} is unavailable: "
                    f"{reason if reason is not None else 'unknown reason'}"
                )
            schema = await client.get_schema(args.module)
            if not schema.get("settings"):
                raise ValidationError(
                    f"module {args.module} has no configurable settings"
                )
            patch = build_module_patch(args.assignments, schema)
            save_supported = any(
                isinstance(item, dict) and item.get("persist") == "hardware_flash"
                for item in schema.get("settings", [])
            )
            save_option = bool(args.save) and save_supported
            result = await client.apply(args.module, patch, {"save": save_option})
            state = await client.get_state(args.module)
            errors = list(result.get("errors", []))
            if args.json:
                print(
                    json.dumps(
                        {"result": result, "state": state},
                        indent=2,
                        ensure_ascii=False,
                        sort_keys=True,
                    )
                )
            else:
                header = "Apply failed" if errors else "Applied"
                print(
                    f"{header} {args.module} "
                    f"(verification={result.get('verification')}, "
                    f"save={save_option})"
                )
                for warning in result.get("warnings", []):
                    print(f"warning: {warning}")
                print(render_module_state(args.module, state))
            if errors:
                for error in errors:
                    print(f"error: {error}", file=sys.stderr)
                return 1
            return 0
    finally:
        await client.close()
    raise ValidationError(f"unknown module command: {subcommand}")
