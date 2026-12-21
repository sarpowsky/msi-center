"""Board profile loading from bundled TOML metadata files."""

from __future__ import annotations

import tomllib
from dataclasses import replace
from pathlib import Path
from typing import Any

from msi_center.core.errors import ProfileError
from msi_center.core.models import (
    BoardProfile,
    DmiIdentity,
    FanCurveProfile,
    KeyboardRgbProfile,
)

DEFAULT_PROFILES_DIR = Path(__file__).resolve().parent.parent / "data" / "boards"


def _parse_int(value: Any) -> int:
    if isinstance(value, bool):
        raise ValueError("boolean is not a valid integer")
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        return int(value, 0)
    raise ValueError(f"unsupported integer value: {value!r}")


def _parse_version_allowlist(raw: Any, label: str) -> tuple[str, ...]:
    if not isinstance(raw, list):
        raise ValueError(f"{label} must be a list of version strings")
    versions: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            raise ValueError(f"{label} entries must be strings")
        text = item.strip()
        if not text or len(text) > 64 or not text.isprintable():
            raise ValueError(f"{label} entries must be printable non-empty strings")
        versions.append(text)
    return tuple(versions)


def _parse_profile(path: Path) -> BoardProfile:
    try:
        data: dict[str, Any] = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ProfileError(f"Failed to load board profile {path}: {exc}") from exc

    try:
        board = data["board"]
        if not isinstance(board, dict):
            raise TypeError("'board' must be a table")
        profile_id = str(board["id"])
        raw_products = board.get("products", [])
        if not isinstance(raw_products, list):
            raise TypeError("'products' must be a list")
        products = tuple(str(item) for item in raw_products)
        notes = str(board.get("notes", ""))
    except (KeyError, TypeError) as exc:
        raise ProfileError(f"Invalid board profile {path}: {exc}") from exc

    kb_rgb: KeyboardRgbProfile | None = None
    lighting = data.get("lighting", {})
    kb_data = lighting.get("kb_rgb") if isinstance(lighting, dict) else None
    if isinstance(kb_data, dict):
        try:
            vid = _parse_int(kb_data["vid"])
            pid = _parse_int(kb_data["pid"])
            if not (0 <= vid <= 0xFFFF) or not (0 <= pid <= 0xFFFF):
                raise ValueError("vid/pid must be 16-bit values")
            kb_rgb = KeyboardRgbProfile(
                protocol=str(kb_data["protocol"]),
                vid=vid,
                pid=pid,
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ProfileError(f"Invalid lighting.kb_rgb section in {path}: {exc}") from exc

    fan_curve: FanCurveProfile | None = None
    fan_data = data.get("fan_curve")
    if fan_data is not None:
        if not isinstance(fan_data, dict):
            raise ProfileError(f"Invalid fan_curve section in {path}: must be a table")
        try:
            if fan_data.get("verified") is not True:
                raise ValueError("fan_curve must be explicitly hardware-verified")
            mode_register = _parse_int(fan_data["mode_register"])
            auto_value = _parse_int(fan_data["auto_value"])
            manual_value = _parse_int(fan_data["manual_value"])
            curve_register = _parse_int(fan_data["curve_register"])
            max_points = _parse_int(fan_data["max_points"])
            temp_min = _parse_int(fan_data.get("temp_min", 30))
            temp_max = _parse_int(fan_data.get("temp_max", 100))
            min_top_fan = _parse_int(fan_data.get("min_top_fan", 70))
            if not 0 <= mode_register <= 255 or not 0 <= curve_register <= 255:
                raise ValueError("register offsets must be 0..255")
            if not 0 <= auto_value <= 255 or not 0 <= manual_value <= 255:
                raise ValueError("mode values must be 0..255")
            if auto_value == manual_value:
                raise ValueError("auto_value and manual_value must differ")
            if not 2 <= max_points <= 8:
                raise ValueError("max_points must be 2..8")
            if curve_register + max_points * 2 > 256:
                raise ValueError("curve registers exceed the 256-byte EC space")
            if curve_register <= mode_register < curve_register + max_points * 2:
                raise ValueError("mode_register must not overlap curve registers")
            if not 0 <= temp_min < temp_max <= 150:
                raise ValueError("temperature bounds must satisfy 0 <= min < max <= 150")
            if not 0 <= min_top_fan <= 100:
                raise ValueError("min_top_fan must be 0..100")
            bios_versions = _parse_version_allowlist(
                fan_data.get("bios_versions", []), "bios_versions"
            )
            ec_fw_versions = _parse_version_allowlist(
                fan_data.get("ec_fw_versions", []), "ec_fw_versions"
            )
            if not bios_versions and not ec_fw_versions:
                raise ValueError(
                    "fan_curve requires bios_versions or ec_fw_versions allowlist"
                )
        except (KeyError, TypeError, ValueError) as exc:
            raise ProfileError(f"Invalid fan_curve section in {path}: {exc}") from exc
        fan_curve = FanCurveProfile(
            mode_register=mode_register,
            auto_value=auto_value,
            manual_value=manual_value,
            curve_register=curve_register,
            max_points=max_points,
            temp_min=temp_min,
            temp_max=temp_max,
            min_top_fan=min_top_fan,
            bios_versions=bios_versions,
            ec_fw_versions=ec_fw_versions,
        )

    quirks = data.get("quirks", {})
    suggested: tuple[str, ...] = ()
    if isinstance(quirks, dict):
        raw_conflicts = quirks.get("suggested_external_conflicts", [])
        if isinstance(raw_conflicts, list):
            suggested = tuple(str(item) for item in raw_conflicts)

    return BoardProfile(
        id=profile_id,
        products=products,
        notes=notes,
        kb_rgb=kb_rgb,
        suggested_conflicts=suggested,
        fan_curve=fan_curve,
    )


def load_board_profile(
    identity: DmiIdentity,
    profiles_dir: Path | None = None,
) -> BoardProfile | None:
    directory = DEFAULT_PROFILES_DIR if profiles_dir is None else profiles_dir
    if not directory.is_dir():
        return None
    board = (identity.board_name or "").strip().casefold()
    product = (identity.product_name or "").strip().casefold()
    profiles = [_parse_profile(path) for path in sorted(directory.glob("*.toml"))]
    if board:
        for profile in profiles:
            if profile.id.strip().casefold() == board:
                return profile
    if product:
        for profile in profiles:
            if any(product == item.strip().casefold() for item in profile.products):
                if profile.fan_curve is not None:
                    # EC fan-curve offsets require an exact board match, never
                    # product-name fallback.
                    return replace(profile, fan_curve=None)
                return profile
    return None
