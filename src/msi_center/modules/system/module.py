"""Read-only Dashboard / System module backed by DeviceSnapshot."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from msi_center.core.doctor import build_doctor_report
from msi_center.core.errors import ValidationError
from msi_center.core.modules import (
    ApplyOptions,
    ApplyResult,
    DeviceContext,
    ModuleStatus,
)
from msi_center.core.schema import SettingsSchema
from msi_center.core.snapshot import DeviceSnapshot, device_payload, status_dict

EMPTY_SCHEMA = SettingsSchema([])
_TRUE = frozenset({"on", "1", "true", "yes"})
_FALSE = frozenset({"off", "0", "false", "no"})


def _parse_bool(raw: str | None) -> bool | None:
    if raw is None:
        return None
    token = raw.strip().lower()
    if token in _TRUE:
        return True
    if token in _FALSE:
        return False
    return None


class SystemModule:
    name = "system"
    title = "Dashboard"
    description = "Live temperatures, fans, battery summary, device info and module health"
    requires: tuple[str, ...] = ("dmi", "hwmon")
    provides_ui = True

    def __init__(self) -> None:
        self._snapshot: DeviceSnapshot | None = None
        self._state = "degraded"
        self._reason: str | None = "not_probed"

    def _evaluate(self, snapshot: DeviceSnapshot) -> ModuleStatus:
        self._snapshot = snapshot
        telemetry = status_dict(snapshot)
        msi_ec = snapshot.msi_ec
        has_data = bool(
            telemetry["temperatures"]
            or telemetry["fans"]
            or snapshot.batteries
            or msi_ec.platform_device_present
            or msi_ec.cpu_temperature_c is not None
            or msi_ec.gpu_temperature_c is not None
        )
        if not has_data:
            self._state = "degraded"
            self._reason = "telemetry_unavailable"
            return ModuleStatus(state="degraded", reason=self._reason, capabilities={})
        self._state = "available"
        self._reason = None
        warnings = self._warnings(snapshot)
        capabilities: dict[str, dict[str, Any]] = {
            "system.telemetry": {
                "temperatures": len(telemetry["temperatures"]),
                "fans": len(telemetry["fans"]),
                "batteries": len(snapshot.batteries),
            },
            "system.device_info": {
                "board_profile": (
                    snapshot.board_profile.id if snapshot.board_profile is not None else None
                ),
            },
            "system.health": {"warnings": len(warnings)},
        }
        return ModuleStatus(state="available", capabilities=capabilities)

    def probe(self, ctx: DeviceContext) -> ModuleStatus:
        return self._evaluate(ctx.snapshot)

    def update_snapshot(self, snapshot: DeviceSnapshot) -> None:
        self._evaluate(snapshot)

    def schema(self) -> SettingsSchema:
        return EMPTY_SCHEMA

    @staticmethod
    def _warnings(snapshot: DeviceSnapshot) -> list[dict[str, str]]:
        report = build_doctor_report(snapshot)
        return [
            {
                "code": finding.code,
                "severity": finding.severity,
                "message": finding.message,
            }
            for finding in report.findings
            if finding.severity in {"high", "medium"}
        ]

    def get_state(self) -> dict[str, Any]:
        snapshot = self._snapshot
        if snapshot is None:
            return {
                "available": False,
                "status": self._state,
                "reason": self._reason,
                "device": {},
                "temperatures": [],
                "fans": [],
                "battery": [],
                "performance": {},
                "warnings": [],
            }
        telemetry = status_dict(snapshot)
        msi_ec = snapshot.msi_ec
        attributes = msi_ec.attributes
        device = dict(device_payload(snapshot.identity))
        device.update(
            {
                "board_profile": (
                    snapshot.board_profile.id if snapshot.board_profile is not None else None
                ),
                "kernel_release": snapshot.kernel_release,
                "msi_ec_fw_version": attributes.get("fw_version"),
                "msi_ec_fw_release_date": attributes.get("fw_release_date"),
                "msi_ec_module_version": msi_ec.module_version,
                "msi_ec_module_source": (
                    msi_ec.module_file.source if msi_ec.module_file is not None else None
                ),
            }
        )
        battery = [
            {
                "name": item.name,
                "capacity_percent": item.capacity_percent,
                "status": item.status,
                "health_percent": item.health_percent,
                "charge_limit": item.charge_limit,
                "charge_start": item.charge_start,
            }
            for item in snapshot.batteries
        ]
        performance = {
            "shift_mode": attributes.get("shift_mode"),
            "fan_mode": attributes.get("fan_mode"),
            "cooler_boost": _parse_bool(attributes.get("cooler_boost")),
            "super_battery": _parse_bool(attributes.get("super_battery")),
        }
        return {
            "available": self._state == "available",
            "status": self._state,
            "reason": self._reason,
            "device": device,
            "temperatures": telemetry["temperatures"],
            "fans": telemetry["fans"],
            "battery": battery,
            "performance": performance,
            "warnings": self._warnings(snapshot),
        }

    def apply(self, patch: Mapping[str, Any], options: ApplyOptions) -> ApplyResult:
        raise ValidationError("system dashboard is read-only")

    def export_profile(self) -> dict[str, Any]:
        return {}

    def on_profile(
        self, settings: Mapping[str, Any], options: ApplyOptions
    ) -> ApplyResult:
        raise ValidationError("system dashboard is read-only")

    def on_boot_restore(self, saved: Mapping[str, Any]) -> ApplyResult:
        raise ValidationError("system dashboard is read-only")
