"""System controls backed by allowlisted msi-ec toggles and LED backlight."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from msi_center.backends.host import HostSystem
from msi_center.backends.leds import read_led_brightness, write_led_brightness
from msi_center.backends.msi_ec import MsiEcBackend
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
_BOOL_KEYS = ("webcam", "webcam_block", "usb_power_share")
_ENUM_KEYS = ("fn_key", "win_key")
_KEY_ORDER = ("webcam", "webcam_block", "fn_key", "win_key", "usb_power_share")
_RELEVANT_ATTRIBUTES = (*_BOOL_KEYS, *_ENUM_KEYS)
_BOOL_LABELS = {
    "webcam": ("Webcam", "Enable the built-in webcam via msi-ec"),
    "webcam_block": ("Block webcam", "Block webcam access in firmware via msi-ec"),
    "usb_power_share": (
        "USB power share",
        "Charge USB devices while the laptop is off via msi-ec",
    ),
}
_ENUM_LABELS = {
    "fn_key": ("Fn key side", "Which side acts as the Fn key via msi-ec"),
    "win_key": ("Win key side", "Which side acts as the Windows key via msi-ec"),
}
_ENUM_CHOICES = ("left", "right")
_LED_PREFERRED_NAME = "msiacpi::kbd_backlight"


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


def _select_backlight_led(
    snapshot: Any,
) -> tuple[str, int, int] | None:
    candidates = [
        led
        for led in snapshot.leds
        if isinstance(led.name, str)
        and led.name.endswith("::kbd_backlight")
        and isinstance(led.brightness, int)
        and isinstance(led.max_brightness, int)
        and not isinstance(led.max_brightness, bool)
        and led.max_brightness > 0
    ]
    if not candidates:
        return None
    candidates.sort(
        key=lambda led: (led.name != _LED_PREFERRED_NAME, led.name)
    )
    selected = candidates[0]
    assert selected.brightness is not None and selected.max_brightness is not None
    return selected.name, int(selected.brightness), int(selected.max_brightness)


class SystemControlsModule:
    name = "system_controls"
    title = "System Controls"
    description = "Webcam, Fn/Win key swap, USB power share and keyboard backlight"
    requires: tuple[str, ...] = ("msi_ec", "leds")
    provides_ui = True

    def __init__(self) -> None:
        self._host: HostSystem | None = None
        self._backend: MsiEcBackend | None = None
        self._available = False
        self._reason: str | None = "not_probed"
        self._schema: SettingsSchema = EMPTY_SCHEMA
        self._led_name: str | None = None
        self._led_max: int = 0
        self._warnings: list[str] = []
        self._exposed_keys: tuple[str, ...] = ()

    def _set_unavailable(self, reason: str) -> ModuleStatus:
        self._available = False
        self._reason = reason
        self._schema = EMPTY_SCHEMA
        self._led_name = None
        self._led_max = 0
        self._warnings = []
        self._exposed_keys = ()
        return ModuleStatus(state="unavailable", reason=reason, capabilities={})

    def probe(self, ctx: DeviceContext) -> ModuleStatus:
        if ctx.host is None:
            return self._set_unavailable("backend_unavailable")
        host = ctx.host
        snapshot = ctx.snapshot
        backend = MsiEcBackend(host)
        ec = snapshot.msi_ec
        self._host = host
        self._backend = backend
        self._warnings = []

        specs: list[SettingSpec] = []
        capabilities: dict[str, dict[str, Any]] = {}
        exposed: list[str] = []
        if ec.platform_device_present:
            for key in _KEY_ORDER:
                if key not in ec.attributes:
                    continue
                if key in _BOOL_KEYS:
                    current_bool = backend.read_bool(key)
                    if current_bool is None:
                        continue
                    label, description = _BOOL_LABELS[key]
                    specs.append(
                        SettingSpec(
                            key=key,
                            kind="bool",
                            label=label,
                            description=description,
                            persist="daemon",
                        )
                    )
                    capabilities[f"system_controls.{key}"] = {
                        "current": current_bool,
                        "source": backend.source(key),
                    }
                    exposed.append(key)
                else:
                    current_enum = backend.read_attribute(key)
                    if current_enum is None:
                        continue
                    label, description = _ENUM_LABELS[key]
                    specs.append(
                        SettingSpec(
                            key=key,
                            kind="enum",
                            label=label,
                            description=description,
                            choices=_ENUM_CHOICES,
                            persist="daemon",
                        )
                    )
                    capabilities[f"system_controls.{key}"] = {
                        "choices": list(_ENUM_CHOICES),
                        "current": current_enum,
                        "source": backend.source(key),
                    }
                    exposed.append(key)

        led = _select_backlight_led(snapshot)
        self._led_name = None
        self._led_max = 0
        if led is not None:
            led_name, current, maximum = led
            self._led_name = led_name
            self._led_max = maximum
            specs.append(
                SettingSpec(
                    key="keyboard_backlight",
                    kind="int",
                    label="Keyboard backlight",
                    description=f"Keyboard backlight brightness (0-{maximum}) via leds",
                    min_value=0,
                    max_value=maximum,
                    persist="daemon",
                )
            )
            capabilities["system_controls.keyboard_backlight"] = {
                "current": current,
                "max_brightness": maximum,
                "led": led_name,
                "source": f"/sys/class/leds/{led_name}/brightness",
            }
            exposed.append("keyboard_backlight")

        if not specs:
            return self._set_unavailable(_probe_reason(ec, backend))

        if not any(key in exposed for key in _RELEVANT_ATTRIBUTES):
            reason = _probe_reason(ec, backend)
            self._warnings.append(
                f"msi-ec controls unavailable ({reason}); only keyboard backlight is available"
            )

        self._available = True
        self._reason = None
        self._schema = SettingsSchema(specs)
        self._exposed_keys = tuple(exposed)
        return ModuleStatus(state="available", capabilities=capabilities)

    def schema(self) -> SettingsSchema:
        return self._schema

    def validate_settings(self, settings: Mapping[str, Any]) -> None:
        if (
            "fn_key" in settings
            and "win_key" in settings
            and settings["fn_key"] == settings["win_key"]
        ):
            raise ValidationError("fn_key and win_key must be opposite sides")

    def get_state(self) -> dict[str, Any]:
        if (
            not self._available
            or self._backend is None
            or self._host is None
        ):
            return {
                "available": False,
                "reason": self._reason,
                "settings": {},
                "warnings": [],
                "verification": "read_back",
            }
        settings: dict[str, Any] = {}
        for spec in self._schema.specs:
            if spec.key in _BOOL_KEYS:
                settings[spec.key] = self._backend.read_bool(spec.key)
            elif spec.key in _ENUM_KEYS:
                settings[spec.key] = self._backend.read_attribute(spec.key)
            elif spec.key == "keyboard_backlight" and self._led_name is not None:
                settings[spec.key] = read_led_brightness(
                    self._host, self._led_name
                )
        return {
            "available": True,
            "reason": None,
            "settings": settings,
            "warnings": list(self._warnings),
            "verification": "read_back",
        }

    def apply(self, patch: Mapping[str, Any], options: ApplyOptions) -> ApplyResult:
        if (
            not self._available
            or self._backend is None
            or self._host is None
        ):
            raise UnavailableError(
                f"system_controls unavailable: {self._reason or 'unknown reason'}"
            )
        if not isinstance(patch, Mapping) or not patch:
            raise ValidationError("empty settings patch")
        normalized = self._schema.validate(patch)
        backend = self._backend
        host = self._host
        if (
            "fn_key" in self._exposed_keys
            and "win_key" in self._exposed_keys
        ):
            fn_value = normalized.get("fn_key", backend.read_attribute("fn_key"))
            win_value = normalized.get("win_key", backend.read_attribute("win_key"))
            if (
                isinstance(fn_value, str)
                and isinstance(win_value, str)
                and fn_value == win_value
            ):
                raise ValidationError("fn_key and win_key must be opposite sides")
        failed: set[str] = set()
        errors: list[str] = []
        for key, value in normalized.items():
            try:
                if key == "keyboard_backlight":
                    if self._led_name is None:
                        raise BackendError("keyboard backlight LED is unavailable")
                    write_led_brightness(
                        host, self._led_name, int(value), self._led_max
                    )
                elif key in _BOOL_KEYS:
                    backend.write_attribute(key, "on" if value else "off")
                else:
                    backend.write_attribute(key, str(value))
            except (BackendError, ValueError) as exc:
                failed.add(key)
                errors.append(f"{key}: {exc}")

        read_back: dict[str, Any] = {}
        applied: dict[str, Any] = {}
        for key, value in normalized.items():
            if key == "keyboard_backlight":
                actual: Any = (
                    read_led_brightness(host, self._led_name)
                    if self._led_name is not None
                    else None
                )
            elif key in _BOOL_KEYS:
                actual = backend.read_bool(key)
            else:
                actual = backend.read_attribute(key)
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
            warnings=tuple(self._warnings),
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
