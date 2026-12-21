"""Logical diagnostics ("doctor") built from a DeviceSnapshot."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from msi_center.core.models import HidrawDevice
from msi_center.core.snapshot import DeviceSnapshot, device_payload, dump_dict

SEVERITIES = ("high", "medium", "low", "info", "ok")
_DEFAULT_CONFLICT_TOOLS = ("mcontrolcenter", "isw", "openrgb")
_TOOL_RESOURCES = {"mcontrolcenter": "ec", "isw": "ec", "openrgb": "hidraw"}
_MSI_VENDOR_ID = 0x1462
_POWER_MANAGERS = ("tlp", "power-profiles-daemon")


@dataclass(frozen=True)
class Finding:
    code: str
    severity: str
    message: str
    details: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class DoctorReport:
    findings: tuple[Finding, ...]


def _bool_text(value: bool) -> str:
    return "true" if value else "false"


def _msi_ec_findings(snapshot: DeviceSnapshot) -> list[Finding]:
    msi_ec = snapshot.msi_ec
    details: dict[str, str] = {
        "loaded": _bool_text(msi_ec.loaded),
        "listed_in_modules_load": _bool_text(msi_ec.listed_in_modules_load),
    }
    if msi_ec.module_file is not None:
        details["module_file"] = msi_ec.module_file.logical_path
        details["source"] = msi_ec.module_file.source
    if msi_ec.module_version is not None:
        details["version"] = msi_ec.module_version

    if msi_ec.loaded:
        if not msi_ec.platform_device_present:
            return [
                Finding(
                    "msi_ec_no_device",
                    "high",
                    "msi-ec is loaded but /sys/devices/platform/msi-ec is missing",
                    details,
                )
            ]
        if not msi_ec.attributes:
            return [
                Finding(
                    "msi_ec_attributes_missing",
                    "high",
                    "msi-ec platform device is present but no expected attributes were found",
                    details,
                )
            ]
        ready_details = dict(details)
        for attr_name, detail_name in (
            ("available_shift_modes", "available_shift_modes"),
            ("available_fan_modes", "available_fan_modes"),
        ):
            raw = msi_ec.attributes.get(attr_name)
            if raw:
                ready_details[detail_name] = ",".join(raw.split())
        return [
            Finding(
                "msi_ec_ready",
                "ok",
                "msi-ec is loaded and platform attributes are available",
                ready_details,
            )
        ]

    if msi_ec.module_file is None:
        return [
            Finding(
                "msi_ec_not_installed",
                "medium",
                "msi-ec kernel module not found; install msi-ec-dkms-git or use a kernel "
                "with msi-ec for EC features",
                details,
            )
        ]
    if msi_ec.listed_in_modules_load and not msi_ec.platform_device_present:
        inferred_details = dict(details)
        inferred_details["inferred"] = "true"
        return [
            Finding(
                "msi_ec_unsupported_firmware",
                "high",
                "msi-ec is configured to load but is not loaded and no platform device "
                "exists; EC firmware is likely unsupported (inferred)",
                inferred_details,
            )
        ]
    return [
        Finding(
            "msi_ec_not_loaded",
            "medium",
            "msi-ec is installed but not loaded; load it with modprobe msi-ec or reboot",
            details,
        )
    ]


def _ec_sys_findings(snapshot: DeviceSnapshot) -> list[Finding]:
    ec_sys = snapshot.ec_sys
    if ec_sys.write_support is True:
        return [
            Finding(
                "ec_sys_write_support",
                "high",
                "ec_sys is loaded with write_support=1 (e.g. enabled by isw); raw EC "
                "writes are available to other tools",
                {
                    "loaded": _bool_text(ec_sys.loaded),
                    "configured": _bool_text(ec_sys.write_support_configured),
                    "configured_by": ",".join(ec_sys.write_support_config_files),
                },
            )
        ]
    if ec_sys.write_support_configured:
        return [
            Finding(
                "ec_sys_write_support_configured",
                "medium",
                "modprobe configuration enables ec_sys write_support=1 on next load "
                "(e.g. via isw)",
                {
                    "loaded": _bool_text(ec_sys.loaded),
                    "configured": "true",
                    "configured_by": ",".join(ec_sys.write_support_config_files),
                },
            )
        ]
    return [
        Finding(
            "ec_sys_inactive",
            "ok",
            "ec_sys write support is not enabled",
            {
                "loaded": _bool_text(ec_sys.loaded),
                "configured": _bool_text(ec_sys.write_support_configured),
            },
        )
    ]


def _battery_findings(snapshot: DeviceSnapshot) -> list[Finding]:
    if not snapshot.batteries:
        return []
    if any(battery.charge_limit is not None for battery in snapshot.batteries):
        return []
    return [
        Finding(
            "battery_charge_threshold_missing",
            "medium",
            "No battery exposes charge_control_end_threshold; charge limit control "
            "requires msi-ec EC support",
            {"batteries": ",".join(battery.name for battery in snapshot.batteries)},
        )
    ]


def _hid_findings(snapshot: DeviceSnapshot) -> list[Finding]:
    findings: list[Finding] = []
    expected = snapshot.board_profile.kb_rgb if snapshot.board_profile is not None else None
    scoped_devices: list[HidrawDevice]
    if expected is not None:
        vid_text = f"0x{expected.vid:04x}"
        pid_text = f"0x{expected.pid:04x}"
        matches = [
            device
            for device in snapshot.hidraw_devices
            if device.vid == expected.vid and device.pid == expected.pid
        ]
        scoped_devices = matches
        if matches:
            nodes = ",".join(device.node for device in matches)
            findings.append(
                Finding(
                    "hid_controller_found",
                    "ok",
                    f"RGB keyboard controller {vid_text}:{pid_text} found at {matches[0].node}",
                    {
                        "node": matches[0].node,
                        "nodes": nodes,
                        "vid": vid_text,
                        "pid": pid_text,
                    },
                )
            )
            for device in matches:
                if not device.node_exists:
                    findings.append(
                        Finding(
                            "hid_controller_node_missing",
                            "high",
                            f"{device.node} does not exist in /dev",
                            {"node": device.node},
                        )
                    )
        else:
            findings.append(
                Finding(
                    "hid_controller_missing",
                    "medium",
                    f"Expected RGB keyboard controller {vid_text}:{pid_text} was not found",
                    {"vid": vid_text, "pid": pid_text},
                )
            )
    else:
        scoped_devices = [
            device for device in snapshot.hidraw_devices if device.vid == _MSI_VENDOR_ID
        ]
    for device in scoped_devices:
        if device.world_writable:
            mode_text = f"0o{device.mode:03o}" if device.mode is not None else "unknown"
            findings.append(
                Finding(
                    "hidraw_world_writable",
                    "high",
                    f"{device.node} is world-writable (mode {mode_text}); use uaccess-only "
                    "udev rules",
                    {"node": device.node, "mode": mode_text},
                )
            )
    return findings


def _legacy_findings(snapshot: DeviceSnapshot) -> list[Finding]:
    findings: list[Finding] = []
    for rule in snapshot.legacy_udev_rules:
        if rule.mode_0666:
            findings.append(
                Finding(
                    "legacy_udev_rule",
                    "high",
                    f"Legacy udev rule {rule.path} grants MODE=0666; remove it with: "
                    "sudo msi-center migrate-katana-rgb",
                    {"path": rule.path, "mode": "0666"},
                )
            )
        else:
            findings.append(
                Finding(
                    "legacy_udev_rule_present",
                    "low",
                    f"Legacy udev rule found: {rule.path}",
                    {"path": rule.path},
                )
            )
    if snapshot.legacy_paths:
        findings.append(
            Finding(
                "legacy_install",
                "low",
                "Legacy msi-katana-rgb install artifacts found; remove them with: "
                "sudo msi-center migrate-katana-rgb",
                {"paths": ",".join(snapshot.legacy_paths)},
            )
        )
    return findings


def _tool_findings(snapshot: DeviceSnapshot) -> list[Finding]:
    findings: list[Finding] = []
    tools = {tool.name: tool for tool in snapshot.tools}
    conflict_tools = (
        snapshot.board_profile.suggested_conflicts
        if snapshot.board_profile is not None
        else _DEFAULT_CONFLICT_TOOLS
    )
    for name in conflict_tools:
        tool = tools.get(name)
        if tool is None:
            continue
        resource = _TOOL_RESOURCES.get(name, "unknown")
        if tool.running:
            findings.append(
                Finding(
                    "competing_tool_running",
                    "high",
                    f"Competing tool {name} is running; it may write hardware state "
                    "outside msi-centered",
                    {
                        "tool": name,
                        "state": "running",
                        "binary": tool.binary or "",
                        "resource": resource,
                    },
                )
            )
        elif tool.installed:
            findings.append(
                Finding(
                    "competing_tool_installed",
                    "low",
                    f"Competing tool {name} is installed; avoid running it alongside "
                    "msi-centered",
                    {
                        "tool": name,
                        "state": "installed",
                        "binary": tool.binary or "",
                        "resource": resource,
                    },
                )
            )

    power_present: list[str] = []
    for name in _POWER_MANAGERS:
        tool = tools.get(name)
        if tool is not None and (tool.installed or tool.running):
            power_present.append(name)
    if len(power_present) > 1:
        findings.append(
            Finding(
                "power_manager_overlap",
                "medium",
                "Both TLP and power-profiles-daemon are present; they can conflict over "
                "power settings",
                {"tools": ",".join(power_present)},
            )
        )
    elif power_present:
        findings.append(
            Finding(
                "power_manager_present",
                "info",
                f"Power manager detected: {power_present[0]}",
                {"tool": power_present[0]},
            )
        )
    return findings


def build_doctor_report(snapshot: DeviceSnapshot) -> DoctorReport:
    findings: list[Finding] = []

    if snapshot.board_profile is not None:
        board_id = snapshot.board_profile.id
        findings.append(
            Finding(
                "board_profile_matched",
                "ok",
                f"Board profile matched: {board_id}",
                {"board": board_id},
            )
        )
    else:
        board_name = snapshot.identity.board_name or "unknown"
        findings.append(
            Finding(
                "board_profile_unknown",
                "info",
                "No board profile found; using generic probing only",
                {"board": board_name},
            )
        )

    findings.extend(_msi_ec_findings(snapshot))
    findings.extend(_battery_findings(snapshot))
    findings.extend(_ec_sys_findings(snapshot))
    findings.extend(_hid_findings(snapshot))
    findings.extend(_legacy_findings(snapshot))
    findings.extend(_tool_findings(snapshot))
    return DoctorReport(findings=tuple(findings))


def summary_counts(findings: tuple[Finding, ...]) -> dict[str, int]:
    counts = {severity: 0 for severity in SEVERITIES}
    for finding in findings:
        if finding.severity in counts:
            counts[finding.severity] += 1
    return counts


def doctor_dict(
    report: DoctorReport,
    snapshot: DeviceSnapshot,
    include_dump: bool = False,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "device": device_payload(snapshot.identity),
        "board_profile": snapshot.board_profile.id if snapshot.board_profile else None,
        "kernel_release": snapshot.kernel_release,
        "findings": [
            {
                "code": finding.code,
                "severity": finding.severity,
                "message": finding.message,
                "details": dict(finding.details),
            }
            for finding in report.findings
        ],
        "summary": summary_counts(report.findings),
    }
    if include_dump:
        result["dump"] = dump_dict(snapshot)
    return result


def render_doctor_text(
    report: DoctorReport,
    snapshot: DeviceSnapshot | None = None,
    include_dump: bool = False,
) -> str:
    lines = ["MSI Center doctor"]
    if snapshot is not None:
        device = device_payload(snapshot.identity)
        vendor = device["sys_vendor"] or "Unknown vendor"
        product = device["product_name"] or "Unknown product"
        board = device["board_name"] or "unknown board"
        profile_id = snapshot.board_profile.id if snapshot.board_profile else "none"
        lines.append(f"Device: {vendor} {product} ({board})")
        lines.append(f"Profile: {profile_id}  Kernel: {snapshot.kernel_release}")

    lines.append("")
    lines.append("Findings:")
    if not report.findings:
        lines.append("  (none)")
    for finding in report.findings:
        lines.append(f"  [{finding.severity.upper()}] {finding.code}: {finding.message}")

    counts = summary_counts(report.findings)
    lines.append("")
    lines.append("Summary: " + ", ".join(f"{counts[s]} {s}" for s in SEVERITIES))

    if include_dump and snapshot is not None:
        lines.append("")
        lines.append("Hardware dump:")
        lines.append(json.dumps(dump_dict(snapshot), indent=2, sort_keys=True, ensure_ascii=False))
    return "\n".join(lines)


def render_doctor_payload(payload: dict[str, Any]) -> str:
    """Render the JSON payload returned by the daemon's Doctor method."""
    device = payload.get("device", {})
    vendor = device.get("sys_vendor") or "Unknown vendor"
    product = device.get("product_name") or "Unknown product"
    board = device.get("board_name") or "unknown board"
    profile = payload.get("board_profile") or "none"
    lines = [
        "MSI Center doctor",
        f"Device: {vendor} {product} ({board})",
        f"Profile: {profile}  Kernel: {payload.get('kernel_release') or 'unknown'}",
        "",
        "Findings:",
    ]
    findings = payload.get("findings", [])
    if not findings:
        lines.append("  (none)")
    for finding in findings:
        severity = str(finding.get("severity", "")).upper()
        lines.append(f"  [{severity}] {finding.get('code')}: {finding.get('message')}")

    summary = payload.get("summary", {})
    lines.append("")
    lines.append(
        "Summary: " + ", ".join(f"{summary.get(severity, 0)} {severity}" for severity in SEVERITIES)
    )
    if "dump" in payload:
        lines.append("")
        lines.append("Hardware dump:")
        lines.append(
            json.dumps(payload["dump"], indent=2, sort_keys=True, ensure_ascii=False)
        )
    return "\n".join(lines)
