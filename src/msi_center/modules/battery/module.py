"""Battery module backed by power_supply charge thresholds and msi-ec."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from msi_center.backends.host import HostSystem
from msi_center.backends.msi_ec import MsiEcBackend
from msi_center.backends.power_supply import (
    charge_limit_path,
    derived_charge_start,
    read_charge_limit,
    validate_battery_name,
    write_charge_control_end_threshold,
)
from msi_center.core.errors import BackendError, UnavailableError, ValidationError
from msi_center.core.modules import (
    ApplyOptions,
    ApplyResult,
    DeviceContext,
    ModuleStatus,
)
from msi_center.core.schema import SettingSpec, SettingsSchema
from msi_center.core.snapshot import DeviceSnapshot

EMPTY_SCHEMA = SettingsSchema([])
_COMPETING_POWER_MANAGERS = ("tlp", "power-profiles-daemon")


def _battery_summaries(snapshot: DeviceSnapshot) -> list[dict[str, Any]]:
    return [
        {
            "name": battery.name,
            "capacity_percent": battery.capacity_percent,
            "status": battery.status,
            "health_percent": battery.health_percent,
        }
        for battery in snapshot.batteries
    ]


def _unavailable_reason(snapshot: Any) -> str:
    if not snapshot.batteries:
        return "battery_missing"
    ec = snapshot.msi_ec
    if ec.platform_device_present:
        return "charge_threshold_unsupported"
    if ec.loaded:
        return "msi_ec_no_device"
    if ec.module_file is None:
        return "msi_ec_missing"
    if ec.listed_in_modules_load:
        return "msi_ec_unsupported_firmware"
    return "msi_ec_not_loaded"


def _power_manager_warnings(snapshot: Any) -> list[str]:
    tools = {tool.name: tool for tool in snapshot.tools}
    warnings: list[str] = []
    for name in _COMPETING_POWER_MANAGERS:
        tool = tools.get(name)
        if tool is not None and (tool.installed or tool.running):
            warnings.append(
                f"{name} detected; it may also manage battery charge thresholds"
            )
    return warnings


class BatteryModule:
    name = "battery"
    title = "Battery"
    description = "Battery charge limit, Super Battery and battery health"
    requires: tuple[str, ...] = ("power_supply", "msi_ec")
    provides_ui = True

    def __init__(self) -> None:
        self._host: HostSystem | None = None
        self._backend: MsiEcBackend | None = None
        self._available = False
        self._reason: str | None = "not_probed"
        self._schema: SettingsSchema = EMPTY_SCHEMA
        self._threshold_battery: str | None = None
        self._has_super_battery = False
        self._batteries: list[dict[str, Any]] = []
        self._warnings: list[str] = []

    def _set_unavailable(self, reason: str) -> ModuleStatus:
        self._available = False
        self._reason = reason
        self._schema = EMPTY_SCHEMA
        self._threshold_battery = None
        self._has_super_battery = False
        return ModuleStatus(state="unavailable", reason=reason, capabilities={})

    def probe(self, ctx: DeviceContext) -> ModuleStatus:
        if ctx.host is None:
            return self._set_unavailable("backend_unavailable")
        host = ctx.host
        snapshot = ctx.snapshot
        backend = MsiEcBackend(host)
        self._host = host
        self._backend = backend
        self._batteries = _battery_summaries(snapshot)
        self._warnings = _power_manager_warnings(snapshot)

        threshold_battery: str | None = None
        unreadable_threshold = False
        for battery in snapshot.batteries:
            try:
                name = validate_battery_name(battery.name)
            except ValueError:
                continue
            path = charge_limit_path(name)
            if not host.exists(path):
                continue
            if host.read_int(path) is None:
                unreadable_threshold = True
                continue
            threshold_battery = name
            break
        has_super = snapshot.msi_ec.attributes.get("super_battery") is not None
        unreadable_super = (not has_super) and backend.attribute_exists("super_battery")

        if threshold_battery is None and not has_super:
            if unreadable_threshold or unreadable_super:
                return self._set_unavailable("permission_denied")
            return self._set_unavailable(_unavailable_reason(snapshot))

        specs: list[SettingSpec] = []
        capabilities: dict[str, dict[str, Any]] = {}
        if threshold_battery is not None:
            end = read_charge_limit(host, threshold_battery)
            derived = end is not None
            effective_start = derived_charge_start(end)
            specs.append(
                SettingSpec(
                    key="charge_limit",
                    kind="int",
                    label="Charge limit",
                    description=(
                        "Maximum battery charge percentage (charge_control_end_threshold); "
                        "start threshold is derived by msi-ec as end - 10"
                    ),
                    min_value=0,
                    max_value=100,
                    unit="%",
                    persist="daemon",
                )
            )
            capabilities["battery.charge_limit"] = {
                "min": 0,
                "max": 100,
                "current": end,
                "start_threshold": effective_start,
                "start_derived": derived,
                "source": charge_limit_path(threshold_battery),
            }
        if has_super:
            specs.append(
                SettingSpec(
                    key="super_battery",
                    kind="bool",
                    label="Super Battery",
                    description=(
                        "Conserve battery via msi-ec; overrides performance shift mode "
                        "while enabled"
                    ),
                    persist="daemon",
                )
            )
            capabilities["battery.super_battery"] = {
                "current": backend.read_bool("super_battery"),
                "source": backend.source("super_battery"),
            }

        self._threshold_battery = threshold_battery
        self._has_super_battery = has_super
        self._available = True
        self._reason = None
        self._schema = SettingsSchema(specs)
        return ModuleStatus(state="available", capabilities=capabilities)

    def update_snapshot(self, snapshot: DeviceSnapshot) -> None:
        self._batteries = _battery_summaries(snapshot)
        self._warnings = _power_manager_warnings(snapshot)

    def schema(self) -> SettingsSchema:
        return self._schema

    def _read_threshold_state(self) -> tuple[int | None, int | None, bool]:
        if self._threshold_battery is None or self._host is None:
            return None, None, False
        end = read_charge_limit(self._host, self._threshold_battery)
        return end, derived_charge_start(end), end is not None

    def get_state(self) -> dict[str, Any]:
        if not self._available or self._backend is None:
            return {
                "available": False,
                "reason": self._reason,
                "settings": {},
                "charge_start": None,
                "charge_start_derived": False,
                "battery": list(self._batteries),
                "warnings": list(self._warnings),
                "verification": "read_back",
            }
        settings: dict[str, Any] = {}
        end, start, derived = self._read_threshold_state()
        if self._threshold_battery is not None:
            settings["charge_limit"] = end
        if self._has_super_battery:
            settings["super_battery"] = self._backend.read_bool("super_battery")
        return {
            "available": True,
            "reason": None,
            "settings": settings,
            "charge_start": start,
            "charge_start_derived": derived,
            "battery": list(self._batteries),
            "warnings": list(self._warnings),
            "verification": "read_back",
        }

    def _validate_patch(self, patch: Mapping[str, Any]) -> dict[str, Any]:
        if not isinstance(patch, Mapping) or not patch:
            raise ValidationError("empty settings patch")
        specs = {spec.key: spec for spec in self._schema.specs}
        normalized: dict[str, Any] = {}
        for key, value in patch.items():
            spec = specs.get(key)
            if spec is None:
                raise ValidationError(f"unknown or unsupported setting: {key}")
            if key == "charge_limit":
                if (
                    isinstance(value, bool)
                    or not isinstance(value, int)
                    or not 0 <= value <= 100
                ):
                    raise ValidationError("charge_limit must be an integer between 0 and 100")
                normalized[key] = value
            elif key == "super_battery":
                if not isinstance(value, bool):
                    raise ValidationError("super_battery must be a boolean")
                normalized[key] = value
            else:  # pragma: no cover - schema only contains the two keys above
                raise ValidationError(f"unsupported setting: {key}")
        return normalized

    def apply(self, patch: Mapping[str, Any], options: ApplyOptions) -> ApplyResult:
        if not self._available or self._backend is None or self._host is None:
            raise UnavailableError(f"battery unavailable: {self._reason or 'unknown reason'}")
        normalized = self._validate_patch(patch)
        backend = self._backend
        host = self._host
        warnings = list(self._warnings)
        if normalized.get("super_battery") is True:
            warnings.append("Super Battery overrides performance shift mode while enabled")

        errors: list[str] = []
        failed: set[str] = set()
        if "charge_limit" in normalized:
            assert self._threshold_battery is not None
            try:
                write_charge_control_end_threshold(
                    host, self._threshold_battery, normalized["charge_limit"]
                )
            except BackendError as exc:
                failed.add("charge_limit")
                errors.append(f"charge_limit: {exc}")
        if "super_battery" in normalized:
            wire = "on" if normalized["super_battery"] else "off"
            try:
                backend.write_attribute("super_battery", wire)
            except BackendError as exc:
                failed.add("super_battery")
                errors.append(f"super_battery: {exc}")

        read_back: dict[str, Any] = {}
        applied: dict[str, Any] = {}
        for key, value in normalized.items():
            if key == "charge_limit":
                actual: Any = self._read_threshold_state()[0]
            else:
                actual = backend.read_bool("super_battery")
            read_back[key] = actual
            if key in failed:
                continue
            if actual == value:
                applied[key] = value
            else:
                errors.append(
                    f"{key}: read-back mismatch: requested {value!r}, actual {actual!r}"
                )
        return ApplyResult(
            module=self.name,
            requested=dict(patch),
            applied=applied,
            read_back=read_back,
            verification="read_back",
            warnings=tuple(warnings),
            errors=tuple(errors),
        )

    def export_profile(self) -> dict[str, Any]:
        if not self._available:
            return {}
        settings = self.get_state().get("settings")
        if not isinstance(settings, dict):
            return {}
        return {key: value for key, value in settings.items() if value is not None}

    def on_profile(
        self, settings: Mapping[str, Any], options: ApplyOptions
    ) -> ApplyResult:
        return self.apply(settings, options)

    def on_boot_restore(self, saved: Mapping[str, Any]) -> ApplyResult:
        return self.apply(saved, ApplyOptions())
