"""Experimental fan curve control using board-profiled ec_sys offsets only."""

from __future__ import annotations

import copy
from collections.abc import Mapping
from typing import Any

from msi_center.backends.ec_sys import EC_IO_PATH, EcSysFanCurveBackend
from msi_center.backends.host import HostSystem
from msi_center.core.errors import BackendError, UnavailableError, ValidationError
from msi_center.core.models import FanCurveProfile
from msi_center.core.modules import (
    ApplyOptions,
    ApplyResult,
    DeviceContext,
    ModuleStatus,
)
from msi_center.core.schema import SettingSpec, SettingsSchema

EMPTY_SCHEMA = SettingsSchema([])
RISK_NOTICE = (
    "Experimental EC fan curve control writes raw EC memory through ec_sys. "
    "Incorrect values can cause overheating or hardware damage; use only with a "
    "hardware-verified board profile. Reset by setting mode to auto, disabling "
    "experimental.fan_curves and restarting the daemon, or doing a full power-off / "
    "EC reset. Remove fan_thermal from boot restore and auto-switch profiles too."
)


class FanThermalModule:
    name = "fan_thermal"
    title = "Fan & Thermal"
    description = "Experimental board-profiled EC fan curve control through ec_sys"
    requires: tuple[str, ...] = ("ec_sys",)
    provides_ui = True

    def __init__(self) -> None:
        self._host: HostSystem | None = None
        self._backend: EcSysFanCurveBackend | None = None
        self._profile: FanCurveProfile | None = None
        self._available = False
        self._reason: str | None = "not_probed"
        self._schema: SettingsSchema = EMPTY_SCHEMA
        self._mode: str | None = None
        self._curve: list[list[int]] = []
        self._revert_handle: tuple[EcSysFanCurveBackend, FanCurveProfile] | None = None

    def _set_unavailable(self, reason: str) -> ModuleStatus:
        self._available = False
        self._reason = reason
        self._schema = EMPTY_SCHEMA
        self._profile = None
        self._mode = None
        self._curve = []
        return ModuleStatus(state="unavailable", reason=reason, capabilities={})

    def _write_auto_and_verify(
        self, backend: EcSysFanCurveBackend, profile: FanCurveProfile
    ) -> tuple[bool, str | None]:
        try:
            backend.write_byte(profile.mode_register, profile.auto_value)
        except (BackendError, ValueError) as exc:
            return False, f"auto revert failed: {exc}"
        actual = backend.read_byte(profile.mode_register)
        if actual != profile.auto_value:
            return False, f"auto revert read-back mismatch: actual {actual!r}"
        return True, None

    def _drop_unavailable(self, reason: str) -> ModuleStatus:
        # Best-effort safe revert before an available module is dropped by a re-probe;
        # retain the revert handle if the EC is unreachable so shutdown can retry.
        if self._revert_handle is not None:
            backend, profile = self._revert_handle
            ok, _error = self._write_auto_and_verify(backend, profile)
            if ok:
                self._revert_handle = None
        return self._set_unavailable(reason)

    def _profile_firmware_matches(
        self, profile: FanCurveProfile, snapshot: Any
    ) -> bool:
        bios = snapshot.identity.bios_version
        if bios and bios in profile.bios_versions:
            return True
        ec_fw = snapshot.msi_ec.attributes.get("fw_version")
        return bool(ec_fw and ec_fw in profile.ec_fw_versions)

    def probe(self, ctx: DeviceContext) -> ModuleStatus:
        if ctx.host is None:
            return self._drop_unavailable("backend_unavailable")
        host = ctx.host
        snapshot = ctx.snapshot
        if ctx.config is None or not ctx.config.fan_curves_enabled:
            return self._drop_unavailable("experimental_disabled")
        profile = (
            snapshot.board_profile.fan_curve
            if snapshot.board_profile is not None
            else None
        )
        if profile is None:
            return self._drop_unavailable("fan_curve_profile_missing")
        if profile.max_points < 2:
            return self._drop_unavailable("fan_curve_profile_invalid")
        if not self._profile_firmware_matches(profile, snapshot):
            return self._drop_unavailable("fan_curve_firmware_mismatch")
        ec_sys = snapshot.ec_sys
        if not ec_sys.loaded:
            return self._drop_unavailable("ec_sys_not_loaded")
        if ec_sys.write_support is not True:
            return self._drop_unavailable("ec_sys_write_support_disabled")
        if not host.exists(EC_IO_PATH):
            return self._drop_unavailable("ec_sys_io_missing")
        backend = EcSysFanCurveBackend(host)
        mode_byte = backend.read_byte(profile.mode_register)
        if mode_byte is None:
            return self._drop_unavailable("permission_denied")
        self._host = host
        self._backend = backend
        self._profile = profile
        mode = (
            "auto"
            if mode_byte == profile.auto_value
            else "custom"
            if mode_byte == profile.manual_value
            else None
        )
        self._mode = mode
        if mode == "auto":
            self._curve = []
            # A verified auto byte means no manual state remains to revert.
            self._revert_handle = None
        self._schema = SettingsSchema(
            [
                SettingSpec(
                    key="mode",
                    kind="enum",
                    label="Fan curve mode",
                    description=(
                        "auto uses firmware cooling; custom applies the "
                        "board-profiled EC fan curve"
                    ),
                    choices=("auto", "custom"),
                    risk="experimental",
                    persist="session_only",
                ),
                SettingSpec(
                    key="curve",
                    kind="curve",
                    label="Fan curve",
                    description=(
                        f"{profile.temp_min}-{profile.temp_max}°C to 0-100% fan points "
                        f"(2-{profile.max_points}, monotonic temperatures and fan values, "
                        f"top fan >= {profile.min_top_fan}%)"
                    ),
                    min_items=2,
                    max_items=profile.max_points,
                    min_value=profile.temp_min,
                    max_value=profile.temp_max,
                    risk="experimental",
                    persist="session_only",
                ),
            ]
        )
        self._available = True
        self._reason = None
        capabilities = {
            "fan_thermal.fan_curve": {
                "profile_verified": True,
                "mode": mode,
                "max_points": profile.max_points,
                "min_top_fan": profile.min_top_fan,
                "source": EC_IO_PATH,
                "risk": "experimental",
            }
        }
        return ModuleStatus(state="available", capabilities=capabilities)

    def schema(self) -> SettingsSchema:
        return self._schema

    def validate_settings(self, settings: Mapping[str, Any]) -> None:
        if self._profile is None or "curve" not in settings:
            return
        curve = settings.get("curve")
        if (
            isinstance(curve, list)
            and curve
            and isinstance(curve[-1], (list, tuple))
            and len(curve[-1]) == 2
        ):
            last_fan = curve[-1][1]
            if (
                isinstance(last_fan, int)
                and not isinstance(last_fan, bool)
                and last_fan < self._profile.min_top_fan
            ):
                raise ValidationError(
                    f"curve top fan percent must be at least "
                    f"{self._profile.min_top_fan}"
                )

    def requires_experimental(self, settings: Mapping[str, Any]) -> bool:
        if not settings:
            return False
        if set(settings) == {"mode"} and settings.get("mode") == "auto":
            return False
        return True

    def _decode_curve_from_ec(
        self, profile: FanCurveProfile, raw: bytes | None
    ) -> list[list[int]] | None:
        expected = profile.max_points * 2
        if raw is None or len(raw) != expected:
            return None
        pairs = [[raw[index], raw[index + 1]] for index in range(0, expected, 2)]
        points: list[list[int]] = []
        padding_started = False
        for pair in pairs:
            if points and pair == points[-1]:
                padding_started = True
                continue
            if padding_started:
                return None
            points.append(pair)
        if len(points) < 2:
            return None
        try:
            validated = self._schema.validate({"curve": points})["curve"]
        except ValidationError:
            return None
        if not isinstance(validated, list):
            return None
        return [[int(point[0]), int(point[1])] for point in validated]

    def _raw_curve_points(
        self, profile: FanCurveProfile, raw: bytes | None, point_count: int
    ) -> list[list[int]] | None:
        expected = profile.max_points * 2
        if raw is None or len(raw) != expected:
            return None
        pairs = [[raw[index], raw[index + 1]] for index in range(0, expected, 2)]
        return pairs[:point_count]

    def get_state(self) -> dict[str, Any]:
        if not self._available or self._profile is None or self._backend is None:
            return {
                "available": False,
                "reason": self._reason,
                "settings": {},
                "verification": "read_back",
                "experimental": True,
                "risk_notice": RISK_NOTICE,
                "warnings": [RISK_NOTICE],
            }
        profile = self._profile
        backend = self._backend
        mode_byte = backend.read_byte(profile.mode_register)
        if mode_byte == profile.auto_value:
            settings: dict[str, Any] = {"mode": "auto", "curve": []}
            curve_known = True
        elif mode_byte == profile.manual_value:
            raw = backend.read_bytes(
                profile.curve_register, profile.max_points * 2
            )
            curve = self._decode_curve_from_ec(profile, raw)
            curve_known = curve is not None
            settings = {
                "mode": "custom",
                "curve": curve if curve is not None else [],
            }
        else:
            settings = {"mode": None, "curve": []}
            curve_known = False
        return {
            "available": True,
            "reason": None,
            "settings": settings,
            "curve_known": curve_known,
            "verification": "read_back",
            "experimental": True,
            "risk_notice": RISK_NOTICE,
            "warnings": [RISK_NOTICE],
        }

    def apply(self, patch: Mapping[str, Any], options: ApplyOptions) -> ApplyResult:
        if not self._available or self._profile is None or self._backend is None:
            raise UnavailableError(
                f"fan_thermal unavailable: {self._reason or 'unknown reason'}"
            )
        if not isinstance(patch, Mapping) or not patch:
            raise ValidationError("empty settings patch")
        normalized = self._schema.validate(patch)
        if normalized.get("mode") == "auto" and "curve" in normalized:
            raise ValidationError("curve settings require custom mode")
        if "curve" in normalized and "mode" not in normalized:
            mode = "custom"
        elif "mode" in normalized:
            mode = str(normalized["mode"])
        else:
            mode = self._mode if self._mode in {"auto", "custom"} else "auto"
        if mode == "custom":
            curve = normalized.get("curve", self._curve)
            if not curve:
                raise ValidationError(
                    "custom fan curve mode requires a curve with at least 2 points"
                )
            curve = self._schema.validate({"curve": curve})["curve"]
            self.validate_settings({"curve": curve})
        else:
            curve = []

        profile = self._profile
        backend = self._backend
        warnings: list[str] = [RISK_NOTICE]
        errors: list[str] = []
        applied: dict[str, Any] = {}
        if mode == "custom":
            padded = list(curve) + [curve[-1]] * (profile.max_points - len(curve))
            payload = bytes(int(value) for point in padded for value in point)
            # Never keep cooling on a half-written curve: switch to auto first,
            # verify the curve bytes, then engage manual mode last.
            auto_ok, auto_error = self._write_auto_and_verify(backend, profile)
            if not auto_ok:
                errors.append(f"mode: {auto_error}")
                self._revert_handle = (backend, profile)
            else:
                self._revert_handle = None
                try:
                    backend.write_bytes(profile.curve_register, payload)
                except (BackendError, ValueError) as exc:
                    errors.append(f"fan_curve: {exc}")
                else:
                    raw_written = backend.read_bytes(
                        profile.curve_register, len(payload)
                    )
                    if raw_written != payload:
                        actual_points = self._raw_curve_points(
                            profile, raw_written, len(curve)
                        )
                        errors.append(
                            "fan_curve: read-back mismatch: "
                            f"requested {curve!r}, actual {actual_points!r}"
                        )
                if not errors:
                    try:
                        backend.write_byte(
                            profile.mode_register, profile.manual_value
                        )
                    except (BackendError, ValueError) as exc:
                        errors.append(f"mode: {exc}")
                    else:
                        mode_byte = backend.read_byte(profile.mode_register)
                        if mode_byte != profile.manual_value:
                            errors.append(
                                "mode: read-back mismatch: requested 'custom', "
                                f"actual {mode_byte!r}"
                            )
            if not errors:
                applied = {"mode": "custom", "curve": curve}
                self._mode = "custom"
                self._curve = copy.deepcopy(curve)
                self._revert_handle = (backend, profile)
            else:
                ok, revert_error = self._write_auto_and_verify(backend, profile)
                if ok:
                    self._revert_handle = None
                    self._mode = "auto"
                    self._curve = []
                    warnings.append("fan mode reverted to auto after failure")
                else:
                    self._revert_handle = (backend, profile)
                    errors.append(
                        f"mode: failed to revert to auto: {revert_error}"
                    )
        else:
            auto_ok, auto_error = self._write_auto_and_verify(backend, profile)
            if auto_ok:
                applied = {"mode": "auto"}
                self._mode = "auto"
                self._curve = []
                self._revert_handle = None
            else:
                errors.append(f"mode: {auto_error}")

        mode_byte = backend.read_byte(profile.mode_register)
        actual_mode = (
            "auto"
            if mode_byte == profile.auto_value
            else "custom"
            if mode_byte == profile.manual_value
            else None
        )
        read_back: dict[str, Any] = {"mode": actual_mode}
        if mode == "custom":
            raw_after = backend.read_bytes(
                profile.curve_register, profile.max_points * 2
            )
            read_back["curve"] = self._raw_curve_points(
                profile, raw_after, len(curve)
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
        mode = settings.get("mode")
        if mode == "auto":
            return {"mode": "auto"}
        if mode == "custom":
            curve = settings.get("curve")
            if isinstance(curve, list) and curve:
                return {"mode": "custom", "curve": copy.deepcopy(curve)}
        return {}

    def on_profile(
        self, settings: Mapping[str, Any], options: ApplyOptions
    ) -> ApplyResult:
        return self.apply(settings, options)

    def on_boot_restore(self, saved: Mapping[str, Any]) -> ApplyResult:
        return self.apply(saved, ApplyOptions())

    def _shutdown_result(
        self,
        ok: bool,
        error: str | None,
        backend: EcSysFanCurveBackend,
        profile: FanCurveProfile,
    ) -> ApplyResult:
        actual_byte = backend.read_byte(profile.mode_register)
        actual_mode = (
            "auto"
            if actual_byte == profile.auto_value
            else "custom"
            if actual_byte == profile.manual_value
            else None
        )
        if ok:
            self._revert_handle = None
            if self._profile == profile:
                self._mode = "auto"
                self._curve = []
            return ApplyResult(
                module=self.name,
                requested={"mode": "auto"},
                applied={"mode": "auto"},
                read_back={"mode": "auto"},
                verification="read_back",
                warnings=(RISK_NOTICE,),
            )
        if self._revert_handle is None:
            self._revert_handle = (backend, profile)
        return ApplyResult(
            module=self.name,
            requested={"mode": "auto"},
            applied={},
            read_back={"mode": actual_mode},
            verification="read_back",
            warnings=(RISK_NOTICE,),
            errors=(f"mode: {error or 'auto revert failed'}",),
        )

    def on_shutdown(self) -> ApplyResult | None:
        if self._revert_handle is not None:
            backend, profile = self._revert_handle
            ok, error = self._write_auto_and_verify(backend, profile)
            return self._shutdown_result(ok, error, backend, profile)
        if not self._available or self._profile is None or self._backend is None:
            return None
        profile = self._profile
        backend = self._backend
        if backend.read_byte(profile.mode_register) != profile.manual_value:
            return None
        ok, error = self._write_auto_and_verify(backend, profile)
        return self._shutdown_result(ok, error, backend, profile)
