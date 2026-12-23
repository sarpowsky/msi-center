"""Persistent stores under /var/lib/msi-center (daemon-owned)."""

from __future__ import annotations

import copy
import json
import logging
import os
import re
import tempfile
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from msi_center.backends.host import HostSystem
from msi_center.core.errors import BackendError, ValidationError

PROFILE_NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_BUILTIN_PROFILES: dict[str, dict[str, Any]] = {
    "balanced": {"name": "balanced", "builtin": True, "modules": {}},
    "quiet": {"name": "quiet", "builtin": True, "modules": {}},
    "max": {"name": "max", "builtin": True, "modules": {}},
}
BUILTIN_PROFILES = _BUILTIN_PROFILES

_AUTOMATION_RULES = ("on_battery", "on_ac", "on_ppd_profile")
_PPD_PROFILE_NAMES = frozenset({"power-saver", "balanced", "performance"})
_PROFILE_SCHEMA_VERSION = 1
PROFILE_SCHEMA_VERSION = _PROFILE_SCHEMA_VERSION
_STATE_PATH = "/var/lib/msi-center/state.json"
_PROFILES_DIR = "/var/lib/msi-center/profiles"
_AUTOMATION_PATH = "/var/lib/msi-center/automation.toml"
_LOGGER = logging.getLogger("msi_center.stores")


def _atomic_write(path: Path, content: str) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(tmp_name, 0o644)
            os.replace(tmp_name, path)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
    except OSError as exc:
        raise BackendError(f"failed to write {path}: {exc}") from exc


def _toml_key(key: str) -> str:
    if re.fullmatch(r"[A-Za-z0-9_-]+", key) is not None:
        return key
    return json.dumps(key, ensure_ascii=False)


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_toml_value(item) for item in value) + "]"
    raise ValidationError(f"unsupported TOML value: {value!r}")


def validate_profile_name(name: str) -> str:
    if not isinstance(name, str) or PROFILE_NAME_PATTERN.fullmatch(name) is None:
        raise ValidationError(f"invalid profile name: {name!r}")
    return name


def validate_profile_data(data: Any) -> dict[str, Any]:
    if not isinstance(data, Mapping):
        raise ValidationError("profile data must be an object")
    unknown = set(data) - {"modules", "schema_version"}
    if unknown:
        raise ValidationError(f"unknown profile field: {sorted(unknown)[0]}")
    if "schema_version" in data:
        version = data["schema_version"]
        if (
            isinstance(version, bool)
            or not isinstance(version, int)
            or version != PROFILE_SCHEMA_VERSION
        ):
            raise ValidationError(f"unsupported profile schema version: {version!r}")
    modules_raw = data.get("modules", {})
    if not isinstance(modules_raw, Mapping):
        raise ValidationError("profile 'modules' must be an object")
    modules: dict[str, dict[str, Any]] = {}
    for module_name, settings in modules_raw.items():
        if not isinstance(module_name, str) or not module_name:
            raise ValidationError("profile module names must be non-empty strings")
        if not isinstance(settings, Mapping):
            raise ValidationError(f"settings for module {module_name} must be an object")
        modules[module_name] = {str(key): value for key, value in settings.items()}
    return {"schema_version": PROFILE_SCHEMA_VERSION, "modules": modules}


def dump_profile_toml(data: Mapping[str, Any]) -> str:
    modules = data.get("modules", {})
    if not isinstance(modules, Mapping):
        raise ValidationError("profile 'modules' must be an object")
    lines = [f"schema_version = {PROFILE_SCHEMA_VERSION}"]
    for module_name, settings in modules.items():
        if not isinstance(module_name, str) or not module_name:
            raise ValidationError("profile module names must be non-empty strings")
        if not isinstance(settings, Mapping):
            raise ValidationError(f"settings for module {module_name} must be an object")
        lines.append("")
        lines.append(f"[modules.{_toml_key(module_name)}]")
        for key, value in settings.items():
            lines.append(f"{_toml_key(str(key))} = {_toml_value(value)}")
    return "\n".join(lines) + "\n"


def _parse_profile_toml(text: str, source: str = "profile") -> dict[str, Any]:
    if not isinstance(text, str):
        raise ValidationError("profile TOML must be text")
    try:
        data: dict[str, Any] = tomllib.loads(text)
    except (tomllib.TOMLDecodeError, RecursionError) as exc:
        raise ValidationError(f"invalid {source} TOML: {exc}") from exc
    return validate_profile_data(data)


def _read_profile_file(path: Path) -> dict[str, Any]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValidationError(f"invalid profile file {path}: {exc}") from exc
    return _parse_profile_toml(text, source=f"profile file {path}")


def validate_automation_rules(rules: Any) -> dict[str, Any]:
    if not isinstance(rules, Mapping):
        raise ValidationError("automation rules must be an object")
    normalized: dict[str, Any] = {}
    for key, value in rules.items():
        if key not in _AUTOMATION_RULES:
            raise ValidationError(f"unknown automation rule: {key}")
        if key == "on_ppd_profile":
            if not isinstance(value, Mapping):
                raise ValidationError(
                    "automation rule on_ppd_profile must map PPD profiles to profile names"
                )
            mapping: dict[str, str] = {}
            for ppd_profile, profile_name in value.items():
                if not isinstance(ppd_profile, str) or ppd_profile not in _PPD_PROFILE_NAMES:
                    raise ValidationError(
                        f"unknown PPD profile in on_ppd_profile: {ppd_profile!r}"
                    )
                if not isinstance(profile_name, str):
                    raise ValidationError(
                        "automation rule on_ppd_profile values must be profile names"
                    )
                validate_profile_name(profile_name)
                mapping[ppd_profile] = profile_name
            normalized[key] = mapping
            continue
        if not isinstance(value, str):
            raise ValidationError(f"automation rule {key} must be a profile name")
        validate_profile_name(value)
        normalized[str(key)] = value
    return normalized


class StateStore:
    def __init__(self, host: HostSystem) -> None:
        self._path = host.path(_STATE_PATH)
        self._data = self._load()

    def _load(self) -> dict[str, Any]:
        if not self._path.exists():
            return {}
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise BackendError(f"invalid state file {self._path}: {exc}") from exc
        if not isinstance(raw, dict):
            raise BackendError(f"invalid state file {self._path}: root must be an object")
        return raw

    def get(self, key: str, default: Any = None) -> Any:
        return self._data.get(key, default)

    def set(self, key: str, value: Any) -> None:
        new_data = dict(self._data)
        new_data[key] = value
        self._save(new_data)
        self._data = new_data

    def delete(self, key: str) -> None:
        if key not in self._data:
            return
        new_data = dict(self._data)
        del new_data[key]
        self._save(new_data)
        self._data = new_data

    def snapshot(self) -> dict[str, Any]:
        return copy.deepcopy(self._data)

    def _save(self, data: dict[str, Any] | None = None) -> None:
        payload = self._data if data is None else data
        content = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
        _atomic_write(self._path, content)


class ProfileStore:
    def __init__(self, host: HostSystem) -> None:
        self._profiles_dir = host.path(_PROFILES_DIR)

    def _custom_path(self, name: str) -> Path:
        validate_profile_name(name)
        return self._profiles_dir / f"{name}.toml"

    def list_profiles(self) -> list[dict[str, Any]]:
        profiles = [
            {
                "name": name,
                "builtin": True,
                "schema_version": PROFILE_SCHEMA_VERSION,
                "modules": copy.deepcopy(profile["modules"]),
            }
            for name, profile in BUILTIN_PROFILES.items()
        ]
        entries: list[Path] = []
        if self._profiles_dir.is_dir():
            try:
                entries = sorted(self._profiles_dir.glob("*.toml"))
            except OSError:
                entries = []
        for path in entries:
            name = path.stem
            if name in BUILTIN_PROFILES or PROFILE_NAME_PATTERN.fullmatch(name) is None:
                continue
            try:
                data = _read_profile_file(path)
            except ValidationError as exc:
                _LOGGER.warning("skipping malformed profile %s: %s", path, exc)
                continue
            profiles.append(
                {
                    "name": name,
                    "builtin": False,
                    "schema_version": data["schema_version"],
                    "modules": data["modules"],
                }
            )
        return profiles

    def get_profile(self, name: str) -> dict[str, Any]:
        validate_profile_name(name)
        if name in BUILTIN_PROFILES:
            return {
                "name": name,
                "builtin": True,
                "schema_version": PROFILE_SCHEMA_VERSION,
                "modules": copy.deepcopy(BUILTIN_PROFILES[name]["modules"]),
            }
        path = self._custom_path(name)
        if not path.is_file():
            raise ValidationError(f"profile not found: {name}")
        data = _read_profile_file(path)
        return {
            "name": name,
            "builtin": False,
            "schema_version": data["schema_version"],
            "modules": data["modules"],
        }

    def export_profile_toml(self, name: str) -> str:
        return dump_profile_toml(self.get_profile(name))

    def save_profile(self, name: str, data: Any) -> dict[str, Any]:
        validate_profile_name(name)
        if name in BUILTIN_PROFILES:
            raise ValidationError(f"cannot overwrite built-in profile: {name}")
        normalized = validate_profile_data(data)
        _atomic_write(self._custom_path(name), dump_profile_toml(normalized))
        return {
            "name": name,
            "builtin": False,
            "schema_version": normalized["schema_version"],
            "modules": normalized["modules"],
        }

    def delete_profile(self, name: str) -> None:
        validate_profile_name(name)
        if name in BUILTIN_PROFILES:
            raise ValidationError(f"cannot delete built-in profile: {name}")
        path = self._custom_path(name)
        if not path.is_file():
            raise ValidationError(f"profile not found: {name}")
        try:
            path.unlink()
        except OSError as exc:
            raise BackendError(f"failed to delete profile {name}: {exc}") from exc


class AutomationStore:
    def __init__(self, host: HostSystem) -> None:
        self._path = host.path(_AUTOMATION_PATH)

    def load(self) -> dict[str, Any]:
        if not self._path.exists():
            return {}
        try:
            data: dict[str, Any] = tomllib.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError) as exc:
            raise BackendError(f"invalid automation file {self._path}: {exc}") from exc
        return validate_automation_rules(data)

    def save(self, rules: Any) -> None:
        normalized = validate_automation_rules(rules)
        lines: list[str] = []
        tables: list[str] = []
        for key, value in normalized.items():
            if isinstance(value, Mapping):
                tables.append(f"[{_toml_key(key)}]")
                for subkey, subvalue in value.items():
                    tables.append(
                        f"{_toml_key(subkey)} = {_toml_value(subvalue)}"
                    )
                tables.append("")
            else:
                lines.append(f"{_toml_key(key)} = {_toml_value(value)}")
        content_lines = lines
        if lines and tables:
            content_lines.append("")
        content_lines.extend(tables)
        if content_lines and content_lines[-1] == "":
            content_lines.pop()
        _atomic_write(
            self._path,
            "\n".join(content_lines) + ("\n" if content_lines else ""),
        )
