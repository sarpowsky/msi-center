"""CLI commands for auto-switch rules and boot/resume restore configuration."""

from __future__ import annotations

import argparse
import json
from typing import Any

from msi_center.clients.dbus_client import DaemonClient
from msi_center.core.errors import ValidationError

_PPD_OPTIONS = (
    ("power-saver", "ppd_power_saver"),
    ("balanced", "ppd_balanced"),
    ("performance", "ppd_performance"),
)


def _format_scalar(value: Any) -> str:
    if value is True:
        return "true"
    if value is False:
        return "false"
    if value is None:
        return "n/a"
    return str(value)


def _render_mapping(value: Any, indent: int) -> list[str]:
    pad = " " * indent
    lines: list[str] = []
    if isinstance(value, dict):
        if not value:
            lines.append(f"{pad}(none)")
            return lines
        for key, item in value.items():
            if isinstance(item, dict):
                lines.append(f"{pad}{key}:")
                lines.extend(_render_mapping(item, indent + 2))
            elif isinstance(item, list):
                if not item:
                    lines.append(f"{pad}{key}: (none)")
                else:
                    lines.append(f"{pad}{key}: " + ", ".join(str(x) for x in item))
            else:
                lines.append(f"{pad}{key}: {_format_scalar(item)}")
    return lines


def render_automation_rules(rules: dict[str, Any]) -> str:
    lines = ["Automation rules:"]
    lines.extend(_render_mapping(rules, 2))
    return "\n".join(lines)


def render_restore_config(config: dict[str, Any]) -> str:
    lines = ["Boot restore config:"]
    lines.extend(_render_mapping(config, 2))
    return "\n".join(lines)


def render_restore_status(status: dict[str, Any]) -> str:
    lines = ["Restore status:"]
    lines.extend(_render_mapping(status, 2))
    return "\n".join(lines)


async def run_automation_command(args: argparse.Namespace) -> int:
    subcommand = args.automation_command
    client = await DaemonClient.connect()
    try:
        if subcommand == "show":
            current_rules = await client.get_auto_switch()
            if args.json:
                print(
                    json.dumps(
                        current_rules, indent=2, ensure_ascii=False, sort_keys=True
                    )
                )
            else:
                print(render_automation_rules(current_rules))
            return 0
        if subcommand == "set":
            rules: dict[str, Any]
            if args.clear:
                rules = {}
            else:
                rules = dict(await client.get_auto_switch())
                if args.on_ac is not None:
                    if args.on_ac:
                        rules["on_ac"] = args.on_ac
                    else:
                        rules.pop("on_ac", None)
                if args.on_battery is not None:
                    if args.on_battery:
                        rules["on_battery"] = args.on_battery
                    else:
                        rules.pop("on_battery", None)
                ppd = dict(rules.get("on_ppd_profile") or {})
                changed_ppd = False
                for ppd_key, attr in _PPD_OPTIONS:
                    value = getattr(args, attr)
                    if value is None:
                        continue
                    changed_ppd = True
                    if value:
                        ppd[ppd_key] = value
                    else:
                        ppd.pop(ppd_key, None)
                if changed_ppd:
                    if ppd:
                        rules["on_ppd_profile"] = ppd
                    else:
                        rules.pop("on_ppd_profile", None)
            saved = await client.set_auto_switch(rules)
            if args.json:
                print(json.dumps(saved, indent=2, ensure_ascii=False, sort_keys=True))
            else:
                print(render_automation_rules(saved))
            return 0
    finally:
        await client.close()
    raise ValidationError(f"unknown automation command: {subcommand}")


async def run_restore_command(args: argparse.Namespace) -> int:
    subcommand = args.restore_command
    client = await DaemonClient.connect()
    try:
        if subcommand == "show":
            config = await client.get_boot_restore()
            if args.json:
                print(json.dumps(config, indent=2, ensure_ascii=False, sort_keys=True))
            else:
                print(render_restore_config(config))
            return 0
        if subcommand == "set":
            current = await client.get_boot_restore()
            if args.profile is None:
                profile: Any = current.get("profile")
            else:
                profile = args.profile or None
            if args.modules is None:
                modules: Any = current.get("modules", {})
            else:
                try:
                    parsed = json.loads(args.modules)
                except json.JSONDecodeError as exc:
                    raise ValidationError(
                        f"invalid --modules JSON: {exc}"
                    ) from exc
                if not isinstance(parsed, dict):
                    raise ValidationError("--modules must be a JSON object")
                modules = parsed
            saved = await client.set_boot_restore(
                {"profile": profile, "modules": modules}
            )
            if args.json:
                print(json.dumps(saved, indent=2, ensure_ascii=False, sort_keys=True))
            else:
                print(render_restore_config(saved))
            return 0
        if subcommand == "clear":
            cleared = await client.clear_boot_restore()
            if args.json:
                print(json.dumps(cleared, indent=2, ensure_ascii=False, sort_keys=True))
            else:
                print(render_restore_config(cleared))
            return 0
        if subcommand == "status":
            status = await client.get_restore_status()
            if args.json:
                print(json.dumps(status, indent=2, ensure_ascii=False, sort_keys=True))
            else:
                print(render_restore_status(status))
            return 0
    finally:
        await client.close()
    raise ValidationError(f"unknown restore command: {subcommand}")
