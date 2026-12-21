"""Typed settings schema and central validation for modules."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from msi_center.core.errors import ValidationError

_ALLOWED_KINDS = {
    "bool",
    "enum",
    "int",
    "range",
    "color",
    "color_list",
    "list",
    "duration",
    "curve",
}
_ALLOWED_RISKS = {"normal", "experimental"}
_ALLOWED_PERSIST = {"hardware_flash", "daemon", "session_only"}


@dataclass(frozen=True)
class SettingSpec:
    key: str
    kind: str
    label: str
    description: str = ""
    choices: tuple[str, ...] = ()
    min_value: int | float | None = None
    max_value: int | float | None = None
    min_items: int | None = None
    max_items: int | None = None
    unit: str | None = None
    risk: str = "normal"
    persist: str = "daemon"
    live_apply: bool = True

    def __post_init__(self) -> None:
        if not self.key or any(char.isspace() for char in self.key):
            raise ValueError(f"invalid setting key: {self.key!r}")
        if self.kind not in _ALLOWED_KINDS:
            raise ValueError(f"invalid setting kind: {self.kind!r}")
        if self.risk not in _ALLOWED_RISKS:
            raise ValueError(f"invalid setting risk: {self.risk!r}")
        if self.persist not in _ALLOWED_PERSIST:
            raise ValueError(f"invalid setting persist class: {self.persist!r}")
        if self.kind == "enum" and not self.choices:
            raise ValueError(f"enum setting {self.key!r} requires choices")
        if (
            self.min_value is not None
            and self.max_value is not None
            and self.min_value > self.max_value
        ):
            raise ValueError(f"setting {self.key!r} has min_value > max_value")
        if self.min_items is not None and self.min_items < 0:
            raise ValueError(f"setting {self.key!r} has negative min_items")
        if self.max_items is not None and self.max_items < 0:
            raise ValueError(f"setting {self.key!r} has negative max_items")
        if (
            self.min_items is not None
            and self.max_items is not None
            and self.min_items > self.max_items
        ):
            raise ValueError(f"setting {self.key!r} has min_items > max_items")

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "kind": self.kind,
            "label": self.label,
            "description": self.description,
            "choices": list(self.choices),
            "min_value": self.min_value,
            "max_value": self.max_value,
            "min_items": self.min_items,
            "max_items": self.max_items,
            "unit": self.unit,
            "risk": self.risk,
            "persist": self.persist,
            "live_apply": self.live_apply,
        }


def _validate_value(spec: SettingSpec, value: Any) -> Any:
    key = spec.key
    if spec.kind == "bool":
        if not isinstance(value, bool):
            raise ValidationError(f"{key} must be a boolean")
        return value
    if spec.kind == "enum":
        if not isinstance(value, str) or value not in spec.choices:
            choices = ", ".join(spec.choices)
            raise ValidationError(f"{key} must be one of: {choices}")
        return value
    if spec.kind in {"int", "range"}:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValidationError(f"{key} must be an integer")
        if spec.min_value is not None and value < spec.min_value:
            raise ValidationError(f"{key} must be >= {spec.min_value}")
        if spec.max_value is not None and value > spec.max_value:
            raise ValidationError(f"{key} must be <= {spec.max_value}")
        return value
    if spec.kind == "color":
        if not isinstance(value, (list, tuple)) or len(value) != 3:
            raise ValidationError(f"{key} must be an [r, g, b] color")
        for channel in value:
            if (
                isinstance(channel, bool)
                or not isinstance(channel, int)
                or not 0 <= channel <= 255
            ):
                raise ValidationError(f"{key} color channels must be integers in 0..255")
        return list(value)
    if spec.kind == "color_list":
        if not isinstance(value, (list, tuple)):
            raise ValidationError(f"{key} must be a list of [r, g, b] colors")
        if spec.min_items is not None and len(value) < spec.min_items:
            raise ValidationError(f"{key} must contain at least {spec.min_items} items")
        max_items = 256 if spec.max_items is None else spec.max_items
        if len(value) > max_items:
            raise ValidationError(f"{key} must contain at most {max_items} items")
        normalized_colors: list[list[int]] = []
        for color in value:
            if not isinstance(color, (list, tuple)) or len(color) != 3:
                raise ValidationError(f"{key} entries must be [r, g, b] colors")
            for channel in color:
                if (
                    isinstance(channel, bool)
                    or not isinstance(channel, int)
                    or not 0 <= channel <= 255
                ):
                    raise ValidationError(
                        f"{key} color channels must be integers in 0..255"
                    )
            normalized_colors.append([int(channel) for channel in color])
        return normalized_colors
    if spec.kind == "list":
        if not isinstance(value, (list, tuple)):
            raise ValidationError(f"{key} must be a list")
        if spec.min_items is not None and len(value) < spec.min_items:
            raise ValidationError(f"{key} must contain at least {spec.min_items} items")
        max_items = 256 if spec.max_items is None else spec.max_items
        if len(value) > max_items:
            raise ValidationError(f"{key} must contain at most {max_items} items")
        normalized_items: list[Any] = []
        for item in value:
            if item is None or isinstance(item, (dict, list, tuple, set)):
                raise ValidationError(f"{key} items must be scalar values")
            if isinstance(item, float) and not math.isfinite(item):
                raise ValidationError(f"{key} items must be finite numbers")
            if not isinstance(item, (str, int, float, bool)):
                raise ValidationError(f"{key} items must be scalar values")
            normalized_items.append(item)
        return normalized_items
    if spec.kind == "duration":
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or value < 0
        ):
            raise ValidationError(f"{key} must be a non-negative number of seconds")
        if spec.min_value is not None and value < spec.min_value:
            raise ValidationError(f"{key} must be >= {spec.min_value}")
        if spec.max_value is not None and value > spec.max_value:
            raise ValidationError(f"{key} must be <= {spec.max_value}")
        return value
    if spec.kind == "curve":
        if not isinstance(value, (list, tuple)):
            raise ValidationError(
                f"{key} must be a list of [temperature_c, fan_percent] points"
            )
        if spec.min_items is not None and len(value) < spec.min_items:
            raise ValidationError(f"{key} must contain at least {spec.min_items} items")
        max_items = 64 if spec.max_items is None else spec.max_items
        if len(value) > max_items:
            raise ValidationError(f"{key} must contain at most {max_items} items")
        temp_min = 0 if spec.min_value is None else spec.min_value
        temp_max = 150 if spec.max_value is None else spec.max_value
        normalized_points: list[list[int]] = []
        previous_temp: int | None = None
        previous_fan: int | None = None
        for point in value:
            if not isinstance(point, (list, tuple)) or len(point) != 2:
                raise ValidationError(
                    f"{key} entries must be [temperature_c, fan_percent] pairs"
                )
            temperature, fan = point
            for item in (temperature, fan):
                if isinstance(item, bool) or not isinstance(item, int):
                    raise ValidationError(
                        f"{key} points must contain integers"
                    )
            if not temp_min <= temperature <= temp_max:
                raise ValidationError(
                    f"{key} temperature must be within {temp_min}..{temp_max}"
                )
            if not 0 <= fan <= 100:
                raise ValidationError(f"{key} fan percent must be within 0..100")
            if previous_temp is not None and temperature <= previous_temp:
                raise ValidationError(
                    f"{key} temperatures must be strictly increasing"
                )
            if previous_fan is not None and fan < previous_fan:
                raise ValidationError(
                    f"{key} fan percentages must be non-decreasing"
                )
            normalized_points.append([int(temperature), int(fan)])
            previous_temp = temperature
            previous_fan = fan
        return normalized_points
    raise ValidationError(f"{key} has unsupported kind: {spec.kind}")


class SettingsSchema:
    def __init__(self, specs: Sequence[SettingSpec]) -> None:
        self._specs: dict[str, SettingSpec] = {}
        for spec in specs:
            if spec.key in self._specs:
                raise ValueError(f"duplicate setting key: {spec.key}")
            self._specs[spec.key] = spec

    @property
    def specs(self) -> tuple[SettingSpec, ...]:
        return tuple(self._specs.values())

    def spec(self, key: str) -> SettingSpec | None:
        return self._specs.get(key)

    def validate(self, patch: Mapping[str, Any]) -> dict[str, Any]:
        if not isinstance(patch, Mapping):
            raise ValidationError("settings patch must be an object")
        normalized: dict[str, Any] = {}
        for key, value in patch.items():
            spec = self._specs.get(key)
            if spec is None:
                raise ValidationError(f"unknown setting: {key}")
            normalized[key] = _validate_value(spec, value)
        return normalized

    def has_experimental(self, keys: Sequence[str]) -> bool:
        return any(
            spec is not None and spec.risk == "experimental"
            for spec in (self._specs.get(key) for key in keys)
        )

    def to_dict(self) -> dict[str, Any]:
        return {"settings": [spec.to_dict() for spec in self._specs.values()]}
