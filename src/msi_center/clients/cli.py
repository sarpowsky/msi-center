"""Command line interface (unprivileged D-Bus client for msi-centered)."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from collections.abc import Sequence
from typing import Any

from msi_center import __version__
from msi_center.backends.host import HostSystem
from msi_center.clients.automation_cli import (
    run_automation_command,
    run_restore_command,
)
from msi_center.clients.dbus_client import DaemonClient
from msi_center.clients.lighting_cli import (
    LIGHTING_DIRECTION_CHOICES,
    LIGHTING_EFFECT_CHOICES,
    LIGHTING_PRESETS,
    run_lighting_command,
)
from msi_center.clients.module_cli import run_module_command
from msi_center.clients.profile_cli import run_profile_command
from msi_center.core.doctor import render_doctor_payload
from msi_center.core.errors import MsiCenterError
from msi_center.core.migration import (
    LEGACY_KATANA_RULE,
    legacy_artifacts,
    reload_udev_rules,
    remove_legacy_artifacts,
)


def render_status_text(payload: dict[str, Any]) -> str:
    device = payload["device"]
    vendor = device.get("sys_vendor") or "Unknown vendor"
    product = device.get("product_name") or "Unknown product"
    board = device.get("board_name") or "unknown board"
    lines = [
        f"MSI Center {payload['version']} - status",
        f"Device: {vendor} {product} ({board})",
        f"Profile: {payload.get('board_profile') or 'none'}  "
        f"Kernel: {payload.get('kernel_release') or 'unknown'}",
        f"BIOS: {device.get('bios_version') or 'unknown'}",
    ]

    lines.append("Temperatures:")
    if payload["temperatures"]:
        for reading in payload["temperatures"]:
            lines.append(
                f"  {reading['chip']}/{reading['label']}: {reading['value_c']}°C "
                f"({reading['source']})"
            )
    else:
        lines.append("  (none)")

    lines.append("Fans:")
    if payload["fans"]:
        for reading in payload["fans"]:
            lines.append(
                f"  {reading['chip']}/{reading['label']}: {reading['value']} "
                f"{reading['unit']} ({reading['source']})"
            )
    else:
        lines.append("  (none)")

    lines.append("Battery:")
    if payload["batteries"]:
        for battery in payload["batteries"]:
            capacity = (
                f"{battery['capacity_percent']}%"
                if battery["capacity_percent"] is not None
                else "n/a"
            )
            status = battery["status"] or "unknown"
            limit = (
                f"{battery['charge_limit']}%"
                if battery["charge_limit"] is not None
                else "n/a"
            )
            start = (
                f"{battery['charge_start']}%"
                if battery["charge_start"] is not None
                else "n/a"
            )
            health = (
                f", health: {battery['health_percent']}%"
                if battery.get("health_percent") is not None
                else ""
            )
            lines.append(
                f"  {battery['name']}: {capacity} ({status}){health}, "
                f"charge limit: {limit}, start (derived): {start}"
            )
    else:
        lines.append("  (none)")

    lines.append("msi-ec:")
    msi_ec = payload["msi_ec"]
    if msi_ec["present"]:
        attributes = msi_ec["attributes"]
        if attributes:
            for key in sorted(attributes):
                value = str(attributes[key]).replace("\n", ", ")
                lines.append(f"  {key}: {value}")
        else:
            lines.append("  (no attributes)")
    else:
        lines.append("  (unavailable)")
    return "\n".join(lines)


async def _run_status(json_output: bool) -> int:
    client = await DaemonClient.connect()
    try:
        payload = await client.get_status()
    finally:
        await client.close()
    if json_output:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(render_status_text(payload))
    return 0


async def _run_doctor(json_output: bool, include_dump: bool) -> int:
    client = await DaemonClient.connect()
    try:
        payload = await client.doctor(include_dump=include_dump)
    finally:
        await client.close()
    if json_output:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(render_doctor_payload(payload))
    return 0


def _run_migration(args: argparse.Namespace) -> int:
    if os.geteuid() != 0:
        print(
            "error: migrate-katana-rgb must be run as root "
            "(sudo msi-center migrate-katana-rgb)",
            file=sys.stderr,
        )
        return 1
    host = HostSystem.from_env()
    artifacts = legacy_artifacts(host)
    if not artifacts:
        print("No legacy msi-katana-rgb artifacts found.")
        return 0
    print("Legacy msi-katana-rgb artifacts to remove:")
    for item in artifacts:
        print(f"  {item}")
    if not args.yes:
        try:
            answer = input("Remove these legacy artifacts? [y/N] ").strip().lower()
        except EOFError:
            answer = ""
        if answer not in {"y", "yes"}:
            print("Aborted; no files were removed.")
            return 0
    removed = remove_legacy_artifacts(host, artifacts)
    print(f"Removed {len(removed)} legacy artifact(s).")
    warnings = reload_udev_rules(
        LEGACY_KATANA_RULE in removed,
        real_root=host.root is None,
    )
    for warning in warnings:
        print(f"warning: {warning}", file=sys.stderr)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="msi-center",
        description="MSI laptop control center (unprivileged D-Bus client)",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    status_parser = subparsers.add_parser("status", help="Show device telemetry (read-only)")
    status_parser.add_argument("--json", action="store_true", help="Output JSON")

    doctor_parser = subparsers.add_parser(
        "doctor",
        help="Diagnose MSI hardware interfaces and conflicts (read-only)",
    )
    doctor_parser.add_argument("--json", action="store_true", help="Output JSON")
    doctor_parser.add_argument(
        "--dump",
        action="store_true",
        help="Include a redacted hardware dump",
    )

    lighting_parser = subparsers.add_parser("lighting", help="Control keyboard RGB lighting")
    lighting_sub = lighting_parser.add_subparsers(dest="lighting_command", required=True)

    get_parser = lighting_sub.add_parser("get", help="Show cached lighting state")
    get_parser.add_argument("--json", action="store_true", help="Output JSON")

    set_parser = lighting_sub.add_parser("set", help="Apply lighting settings")
    set_parser.add_argument("--effect", choices=LIGHTING_EFFECT_CHOICES)
    set_parser.add_argument(
        "--colors",
        nargs="+",
        metavar="RRGGBB",
        help="1-13 colors as #rrggbb or rrggbb",
    )
    set_parser.add_argument("--speed", type=float, help="Animation cycle seconds (0.1-60)")
    set_parser.add_argument("--direction", choices=LIGHTING_DIRECTION_CHOICES)
    set_parser.add_argument("--zones", help="Comma-separated zone numbers 1-4, or 'all'")
    set_parser.add_argument("--preset", choices=tuple(sorted(LIGHTING_PRESETS)))
    set_parser.add_argument(
        "--save",
        action="store_true",
        help="Also save to keyboard flash (persists across reboot)",
    )
    set_parser.add_argument("--json", action="store_true", help="Output JSON")

    off_parser = lighting_sub.add_parser("off", help="Turn keyboard lighting off")
    off_parser.add_argument(
        "--save",
        action="store_true",
        help="Also save the off state to keyboard flash",
    )
    off_parser.add_argument("--json", action="store_true", help="Output JSON")

    presets_parser = lighting_sub.add_parser("presets", help="List lighting presets")
    presets_parser.add_argument("--json", action="store_true", help="Output JSON")

    module_parser = subparsers.add_parser(
        "module",
        help="Inspect and configure modules through their schema",
    )
    module_sub = module_parser.add_subparsers(dest="module_command", required=True)

    mod_list = module_sub.add_parser("list", help="List modules and availability")
    mod_list.add_argument("--json", action="store_true", help="Output JSON")

    mod_schema = module_sub.add_parser("schema", help="Show a module's settings schema")
    mod_schema.add_argument("module")
    mod_schema.add_argument("--json", action="store_true", help="Output JSON")

    mod_state = module_sub.add_parser("state", help="Show a module's current state")
    mod_state.add_argument("module")
    mod_state.add_argument("--json", action="store_true", help="Output JSON")

    mod_set = module_sub.add_parser("set", help="Apply KEY=VALUE settings to a module")
    mod_set.add_argument("module")
    mod_set.add_argument("assignments", nargs="+", metavar="KEY=VALUE")
    mod_set.add_argument(
        "--save",
        action="store_true",
        help="Pass save option to the module (e.g. hardware flash where supported)",
    )
    mod_set.add_argument("--json", action="store_true", help="Output JSON")

    profile_parser = subparsers.add_parser(
        "profile",
        help="Manage named profiles",
    )
    profile_sub = profile_parser.add_subparsers(dest="profile_command", required=True)

    prof_list = profile_sub.add_parser("list", help="List available profiles")
    prof_list.add_argument("--json", action="store_true", help="Output JSON")

    prof_show = profile_sub.add_parser("show", help="Show one profile")
    prof_show.add_argument("name")
    prof_show.add_argument("--json", action="store_true", help="Output JSON")
    prof_show.add_argument(
        "--toml", action="store_true", help="Output TOML (same as export)"
    )

    prof_apply = profile_sub.add_parser("apply", help="Apply a profile across modules")
    prof_apply.add_argument("name")
    prof_apply.add_argument(
        "--save",
        action="store_true",
        help="Pass save option to modules (e.g. lighting flash save)",
    )
    prof_apply.add_argument("--json", action="store_true", help="Output JSON")

    prof_save = profile_sub.add_parser(
        "save", help="Save a profile from a TOML/JSON file or stdin"
    )
    prof_save.add_argument("name")
    prof_save.add_argument("file", nargs="?", default="-", help="Input file or '-' for stdin")
    prof_save.add_argument("--json", action="store_true", help="Output JSON")

    prof_import = profile_sub.add_parser("import", help="Import a profile from TOML")
    prof_import.add_argument("name")
    prof_import.add_argument("file", nargs="?", default="-", help="Input file or '-' for stdin")
    prof_import.add_argument("--json", action="store_true", help="Output JSON")

    prof_export = profile_sub.add_parser("export", help="Export a profile as TOML")
    prof_export.add_argument("name")
    prof_export.add_argument("--output", help="Write TOML to this file instead of stdout")
    prof_export.add_argument(
        "--force", action="store_true", help="Overwrite an existing output file"
    )

    prof_delete = profile_sub.add_parser("delete", help="Delete a custom profile")
    prof_delete.add_argument("name")
    prof_delete.add_argument("--json", action="store_true", help="Output JSON")

    automation_parser = subparsers.add_parser(
        "automation",
        help="Show or update auto-switch rules",
    )
    automation_sub = automation_parser.add_subparsers(
        dest="automation_command", required=True
    )
    auto_show = automation_sub.add_parser("show", help="Show automation rules")
    auto_show.add_argument("--json", action="store_true", help="Output JSON")
    auto_set = automation_sub.add_parser(
        "set", help="Update or clear auto-switch rules"
    )
    auto_set.add_argument("--on-ac", help="Profile to apply on AC (empty clears)")
    auto_set.add_argument(
        "--on-battery", help="Profile to apply on battery (empty clears)"
    )
    auto_set.add_argument("--ppd-power-saver", help="Profile for PPD power-saver")
    auto_set.add_argument("--ppd-balanced", help="Profile for PPD balanced")
    auto_set.add_argument("--ppd-performance", help="Profile for PPD performance")
    auto_set.add_argument(
        "--clear", action="store_true", help="Remove all automation rules"
    )
    auto_set.add_argument("--json", action="store_true", help="Output JSON")

    restore_parser = subparsers.add_parser(
        "restore",
        help="Show or configure boot/resume restore",
    )
    restore_sub = restore_parser.add_subparsers(
        dest="restore_command", required=True
    )
    restore_show = restore_sub.add_parser("show", help="Show restore config")
    restore_show.add_argument("--json", action="store_true", help="Output JSON")
    restore_set = restore_sub.add_parser("set", help="Set restore profile/modules")
    restore_set.add_argument(
        "--profile", help="Restore profile name (empty string clears); omit to keep"
    )
    restore_set.add_argument(
        "--modules",
        help="Explicit module settings as a JSON object; omit to keep existing",
    )
    restore_set.add_argument("--json", action="store_true", help="Output JSON")
    restore_clear = restore_sub.add_parser(
        "clear", help="Clear API-set restore config (uses /etc fallback)"
    )
    restore_clear.add_argument("--json", action="store_true", help="Output JSON")
    restore_status = restore_sub.add_parser("status", help="Show restore status")
    restore_status.add_argument("--json", action="store_true", help="Output JSON")

    migrate_parser = subparsers.add_parser(
        "migrate-katana-rgb",
        help="Remove legacy msi-katana-rgb artifacts (must be run as root)",
    )
    migrate_parser.add_argument(
        "--yes",
        action="store_true",
        help="Do not ask for confirmation",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "migrate-katana-rgb":
            return _run_migration(args)
        if args.command == "lighting":
            return asyncio.run(run_lighting_command(args))
        if args.command == "module":
            return asyncio.run(run_module_command(args))
        if args.command == "profile":
            return asyncio.run(run_profile_command(args))
        if args.command == "automation":
            return asyncio.run(run_automation_command(args))
        if args.command == "restore":
            return asyncio.run(run_restore_command(args))
        if args.command == "status":
            return asyncio.run(_run_status(bool(args.json)))
        if args.command == "doctor":
            return asyncio.run(_run_doctor(bool(args.json), bool(args.dump)))
    except MsiCenterError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    parser.error(f"unknown command: {args.command}")
    return 2
