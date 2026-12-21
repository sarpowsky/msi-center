"""Admin-owned daemon configuration (/etc/msi-center/config.toml)."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from typing import Any

from msi_center.backends.host import HostSystem
from msi_center.core.errors import ConfigError

_CONFIG_PATH = "/etc/msi-center/config.toml"
_LOG_LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
_PROFILE_NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")


@dataclass(frozen=True)
class DaemonConfig:
    log_level: str = "INFO"
    fallback_boot_profile: str | None = None
    manual_override: bool = True
    fan_curves_enabled: bool = False


def load_config(host: HostSystem) -> DaemonConfig:
    text = host.read_text(_CONFIG_PATH)
    if not text:
        return DaemonConfig()
    try:
        data: dict[str, Any] = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"invalid config file {_CONFIG_PATH}: {exc}") from exc

    unknown_top = set(data) - {"daemon", "boot", "automation", "experimental"}
    if unknown_top:
        raise ConfigError(f"unknown config section: {sorted(unknown_top)[0]}")

    daemon = data.get("daemon", {})
    boot = data.get("boot", {})
    automation = data.get("automation", {})
    experimental = data.get("experimental", {})
    if not isinstance(daemon, dict):
        raise ConfigError("invalid [daemon] section")
    if not isinstance(boot, dict):
        raise ConfigError("invalid [boot] section")
    if not isinstance(automation, dict):
        raise ConfigError("invalid [automation] section")
    if not isinstance(experimental, dict):
        raise ConfigError("invalid [experimental] section")
    unknown_daemon = set(daemon) - {"log_level"}
    if unknown_daemon:
        raise ConfigError(f"unknown config key: daemon.{sorted(unknown_daemon)[0]}")
    unknown_boot = set(boot) - {"fallback_profile"}
    if unknown_boot:
        raise ConfigError(f"unknown config key: boot.{sorted(unknown_boot)[0]}")
    unknown_automation = set(automation) - {"manual_override"}
    if unknown_automation:
        raise ConfigError(
            f"unknown config key: automation.{sorted(unknown_automation)[0]}"
        )
    unknown_experimental = set(experimental) - {"fan_curves"}
    if unknown_experimental:
        raise ConfigError(
            f"unknown config key: experimental.{sorted(unknown_experimental)[0]}"
        )

    raw_level = daemon.get("log_level", "INFO")
    if not isinstance(raw_level, str):
        raise ConfigError("daemon.log_level must be a string")
    log_level = raw_level.upper()
    if log_level not in _LOG_LEVELS:
        raise ConfigError(f"invalid daemon.log_level: {raw_level!r}")

    raw_profile = boot.get("fallback_profile")
    fallback: str | None
    if raw_profile is None or raw_profile == "":
        fallback = None
    elif isinstance(raw_profile, str):
        if _PROFILE_NAME_PATTERN.fullmatch(raw_profile) is None:
            raise ConfigError(f"invalid boot.fallback_profile: {raw_profile!r}")
        fallback = raw_profile
    else:
        raise ConfigError("boot.fallback_profile must be a string")

    raw_manual = automation.get("manual_override", True)
    if not isinstance(raw_manual, bool):
        raise ConfigError("automation.manual_override must be a boolean")

    raw_fan_curves = experimental.get("fan_curves", False)
    if not isinstance(raw_fan_curves, bool):
        raise ConfigError("experimental.fan_curves must be a boolean")

    return DaemonConfig(
        log_level=log_level,
        fallback_boot_profile=fallback,
        manual_override=raw_manual,
        fan_curves_enabled=raw_fan_curves,
    )
