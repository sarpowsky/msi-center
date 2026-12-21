"""Performance module backed by msi-ec sysfs attributes."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from msi_center.backends.msi_ec import MsiEcBackend, split_choices
from msi_center.core.errors import BackendError, UnavailableError, ValidationError
from msi_center.core.models import MsiEcInfo
from msi_center.core.modules import (
    ApplyOptions,
    ApplyResult,
    DeviceContext,
    ModuleStatus,
)
from msi_center.core.schema import SettingSpec, SettingsSchema

EMPTY_SCHEMA = SettingsSchema([])
_ENUM_CHOICE_ATTRIBUTE = {
    "shift_mode": "available_shift_modes",
    "fan_mode": "available_fan_modes",
}
_RELEVANT_ATTRIBUTES = (
    "available_shift_modes",
    "shift_mode",
    "available_fan_modes",
    "fan_mode",
    "cooler_boost",
)


def _probe_reason(ec: MsiEcInfo, backend: MsiEcBackend) -> str:
    if ec.platform_device_present:
        if not any(name in ec.attributes for name in _RELEVANT_ATTRIBUTES) and any(
            backend.attribute_exists(name) for name in _RELEVANT_ATTRIBUTES
        ):
            return "permission_denied"
        return "msi_ec_attributes_missing"
    if ec.loaded:
        return "msi_ec_no_device"
    if ec.module_file is None:
        return "msi_ec_missing"
    if ec.listed_in_modules_load:
        return "msi_ec_unsupported_firmware"
    return "msi_ec_not_loaded"


class PerformanceModule:
    name = "performance"
    title = "Performance"
    description = "Shift mode, fan mode and Cooler Boost via msi-ec"
    requires: tuple[str, ...] = ("msi_ec",)
    provides_ui = True

    def __init__(self) -> None:
        self._backend: MsiEcBackend | None = None
        self._available = False
        self._reason: str | None = "not_probed"
        self._schema: SettingsSchema = EMPTY_SCHEMA

    def _set_unavailable(self, reason: str) -> ModuleStatus:
        self._available = False
        self._reason = reason
        self._schema = EMPTY_SCHEMA
        return ModuleStatus(state="unavailable", reason=reason, capabilities={})

    def probe(self, ctx: DeviceContext) -> ModuleStatus:
        if ctx.host is None:
            return self._set_unavailable("backend_unavailable")
        backend = MsiEcBackend(ctx.host)
        ec = ctx.snapshot.msi_ec
        if not ec.platform_device_present:
            return self._set_unavailable(_probe_reason(ec, backend))

        specs: list[SettingSpec] = []
        capabilities: dict[str, dict[str, Any]] = {}
        for key, available_key in _ENUM_CHOICE_ATTRIBUTE.items():
            choices = split_choices(ec.attributes.get(available_key))
            if not choices or key not in ec.attributes:
                continue
            specs.append(
                SettingSpec(
                    key=key,
                    kind="enum",
                    label="Shift mode" if key == "shift_mode" else "Fan mode",
                    description=(
                        "MSI-EC performance shift mode (runtime choices from msi-ec)"
                        if key == "shift_mode"
                        else "MSI-EC fan mode (runtime choices from msi-ec)"
                    ),
                    choices=choices,
                    persist="daemon",
                )
            )
            capabilities[f"performance.{key}"] = {
                "choices": list(choices),
                "current": backend.read_attribute(key),
                "source": backend.source(key),
            }
        if "cooler_boost" in ec.attributes:
            specs.append(
                SettingSpec(
                    key="cooler_boost",
                    kind="bool",
                    label="Cooler Boost",
                    description="Force maximum fan cooling via msi-ec",
                    persist="daemon",
                )
            )
            capabilities["performance.cooler_boost"] = {
                "current": backend.read_bool("cooler_boost"),
                "source": backend.source("cooler_boost"),
            }

        if not specs:
            return self._set_unavailable(_probe_reason(ec, backend))

        self._backend = backend
        self._available = True
        self._reason = None
        self._schema = SettingsSchema(specs)
        return ModuleStatus(state="available", capabilities=capabilities)

    def schema(self) -> SettingsSchema:
        return self._schema

    def get_state(self) -> dict[str, Any]:
        if not self._available or self._backend is None:
            return {
                "available": False,
                "reason": self._reason,
                "settings": {},
                "verification": "read_back",
            }
        settings: dict[str, Any] = {}
        for spec in self._schema.specs:
            if spec.kind == "enum":
                settings[spec.key] = self._backend.read_attribute(spec.key)
            elif spec.kind == "bool":
                settings[spec.key] = self._backend.read_bool(spec.key)
        return {
            "available": True,
            "reason": None,
            "settings": settings,
            "verification": "read_back",
        }

    def _validate_patch(self, patch: Mapping[str, Any]) -> dict[str, Any]:
        if not isinstance(patch, Mapping) or not patch:
            raise ValidationError("empty settings patch")
        backend = self._backend
        assert backend is not None
        specs = {spec.key: spec for spec in self._schema.specs}
        normalized: dict[str, Any] = {}
        for key, value in patch.items():
            spec = specs.get(key)
            if spec is None:
                raise ValidationError(f"unknown or unsupported setting: {key}")
            if spec.kind == "enum":
                available_key = _ENUM_CHOICE_ATTRIBUTE[key]
                choices = backend.choices(available_key)
                if not isinstance(value, str) or value not in choices:
                    raise ValidationError(
                        f"{key} must be one of: {', '.join(choices) if choices else '(none)'}"
                    )
                normalized[key] = value
            elif spec.kind == "bool":
                if not isinstance(value, bool):
                    raise ValidationError(f"{key} must be a boolean")
                normalized[key] = value
            else:  # pragma: no cover - schema only contains enum/bool
                raise ValidationError(f"unsupported setting kind: {spec.kind}")
        return normalized

    def apply(self, patch: Mapping[str, Any], options: ApplyOptions) -> ApplyResult:
        if not self._available or self._backend is None:
            raise UnavailableError(
                f"performance unavailable: {self._reason or 'unknown reason'}"
            )
        normalized = self._validate_patch(patch)
        backend = self._backend
        specs = {spec.key: spec for spec in self._schema.specs}
        warnings: list[str] = []
        if "shift_mode" in normalized and backend.read_bool("super_battery") is True:
            warnings.append(
                "super_battery is enabled; shift mode changes may be overridden by the EC"
            )

        errors: list[str] = []
        failed: set[str] = set()
        for key, value in normalized.items():
            wire = "on" if value is True else "off" if value is False else str(value)
            try:
                backend.write_attribute(key, wire)
            except BackendError as exc:
                failed.add(key)
                errors.append(f"{key}: {exc}")

        read_back: dict[str, Any] = {}
        applied: dict[str, Any] = {}
        for key, value in normalized.items():
            spec = specs[key]
            actual = (
                backend.read_attribute(key)
                if spec.kind == "enum"
                else backend.read_bool(key)
            )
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
