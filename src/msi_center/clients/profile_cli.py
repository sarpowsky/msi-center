"""CLI commands for named profiles (run through the msi-centered daemon)."""

from __future__ import annotations

import argparse
import json
import sys
import tomllib
from pathlib import Path
from typing import Any

from msi_center.clients.dbus_client import DaemonClient
from msi_center.core.errors import BackendError, ValidationError
from msi_center.core.stores import validate_profile_data


def _read_text_input(path: str) -> str:
    if path == "-":
        return sys.stdin.read()
    try:
        return Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise BackendError(f"cannot read {path}: {exc}") from exc


def parse_profile_text(text: str) -> dict[str, Any]:
    stripped = text.lstrip()
    if stripped.startswith("{"):
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValidationError(f"invalid profile JSON: {exc}") from exc
        return validate_profile_data(data)
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ValidationError(f"invalid profile TOML: {exc}") from exc
    return validate_profile_data(data)


def _format_scalar(value: Any) -> str:
    if value is True:
        return "true"
    if value is False:
        return "false"
    if value is None:
        return "n/a"
    return str(value)


def _render_lines(value: Any, indent: int) -> list[str]:
    pad = " " * indent
    lines: list[str] = []
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, (dict, list)):
                if isinstance(item, list) and not item:
                    lines.append(f"{pad}{key}: (none)")
                else:
                    lines.append(f"{pad}{key}:")
                    lines.extend(_render_lines(item, indent + 2))
            else:
                lines.append(f"{pad}{key}: {_format_scalar(item)}")
    elif isinstance(value, list):
        if not value:
            lines.append(f"{pad}(none)")
        for item in value:
            if isinstance(item, (dict, list)):
                lines.append(f"{pad}-")
                lines.extend(_render_lines(item, indent + 2))
            else:
                lines.append(f"{pad}- {_format_scalar(item)}")
    else:
        lines.append(f"{pad}{_format_scalar(value)}")
    return lines


def render_profile_list(profiles: list[dict[str, Any]]) -> str:
    lines = ["Profiles:"]
    for profile in profiles:
        kind = "builtin" if profile.get("builtin") else "custom"
        suffix = ", active" if profile.get("active") else ""
        lines.append(f"  {profile.get('name')} ({kind}{suffix})")
    if not profiles:
        lines.append("  (none)")
    return "\n".join(lines)


def render_profile_show(profile: dict[str, Any]) -> str:
    builtin = "yes" if profile.get("builtin") else "no"
    active = "yes" if profile.get("active") else "no"
    lines = [
        f"Profile: {profile.get('name')}",
        f"  builtin: {builtin}",
        f"  active: {active}",
        f"  schema_version: {profile.get('schema_version', 1)}",
        "  modules:",
    ]
    modules = profile.get("modules")
    if not isinstance(modules, dict) or not modules:
        lines.append("    (none)")
    elif isinstance(modules, dict):
        for module_name, settings in modules.items():
            lines.append(f"    {module_name}:")
            lines.extend(_render_lines(settings, 6))
    return "\n".join(lines)


async def run_profile_command(args: argparse.Namespace) -> int:
    subcommand = args.profile_command
    client = await DaemonClient.connect()
    try:
        if subcommand == "list":
            profiles = await client.list_profiles()
            if args.json:
                print(json.dumps(profiles, indent=2, ensure_ascii=False, sort_keys=True))
            else:
                print(render_profile_list(profiles))
            return 0

        if subcommand == "show":
            if args.toml:
                exported = await client.export_profile(args.name)
                print(exported["toml"], end="")
                return 0
            profile = await client.get_profile(args.name)
            if args.json:
                print(json.dumps(profile, indent=2, ensure_ascii=False, sort_keys=True))
            else:
                print(render_profile_show(profile))
            return 0

        if subcommand == "apply":
            result = await client.apply_profile(args.name, {"save": bool(args.save)})
            errors = list(result.get("errors", []))
            if args.json:
                print(json.dumps(result, indent=2, ensure_ascii=False, sort_keys=True))
            else:
                applied_count = len(result.get("results") or {})
                if errors and applied_count:
                    header = "Applied with errors"
                elif errors:
                    header = "Apply failed"
                elif not applied_count:
                    header = "No settings applied"
                else:
                    header = "Applied profile"
                print(f"{header}: {result.get('profile')}")
                for warning in result.get("warnings", []):
                    print(f"warning: {warning}")
            if errors:
                for error in errors:
                    print(f"error: {error}", file=sys.stderr)
                return 1
            return 0

        if subcommand == "save":
            text = _read_text_input(args.file)
            data = parse_profile_text(text)
            saved = await client.save_profile(args.name, data)
            if args.json:
                print(json.dumps(saved, indent=2, ensure_ascii=False, sort_keys=True))
            else:
                print(f"Saved profile: {saved['name']}")
            return 0

        if subcommand == "import":
            text = _read_text_input(args.file)
            if not text.strip():
                raise ValidationError("profile TOML is empty")
            saved = await client.import_profile(args.name, text)
            if args.json:
                print(json.dumps(saved, indent=2, ensure_ascii=False, sort_keys=True))
            else:
                print(f"Imported profile: {saved['name']}")
            return 0

        if subcommand == "export":
            exported = await client.export_profile(args.name)
            if args.output is None or args.output == "-":
                print(exported["toml"], end="")
            else:
                target = Path(args.output)
                if target.exists() and not args.force:
                    raise ValidationError(
                        f"output file already exists: {args.output} "
                        "(use --force to overwrite)"
                    )
                try:
                    target.write_text(exported["toml"], encoding="utf-8")
                except OSError as exc:
                    raise BackendError(
                        f"cannot write {args.output}: {exc}"
                    ) from exc
                print(f"Exported profile {args.name} to {args.output}")
            return 0

        if subcommand == "delete":
            deleted = await client.delete_profile(args.name)
            if args.json:
                print(json.dumps(deleted, indent=2, ensure_ascii=False, sort_keys=True))
            else:
                print(f"Deleted profile: {deleted.get('deleted', args.name)}")
            return 0
    finally:
        await client.close()
    raise ValidationError(f"unknown profile command: {subcommand}")
