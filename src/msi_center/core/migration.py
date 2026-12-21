"""Explicit, allowlisted cleanup of legacy msi-katana-rgb artifacts."""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Callable, Sequence
from typing import Any

from msi_center.backends.host import HostSystem
from msi_center.backends.legacy import LEGACY_INSTALL_PATHS
from msi_center.core.errors import BackendError

LEGACY_KATANA_RULE = "/etc/udev/rules.d/99-msi-katana-rgb.rules"
_ALLOWED_PATHS = frozenset((LEGACY_KATANA_RULE, *LEGACY_INSTALL_PATHS))


def legacy_artifacts(host: HostSystem) -> tuple[str, ...]:
    found: list[str] = []
    for logical in (LEGACY_KATANA_RULE, *LEGACY_INSTALL_PATHS):
        path = host.path(logical)
        if host.exists(logical) or path.is_symlink():
            found.append(logical)
    return tuple(found)


def remove_legacy_artifacts(
    host: HostSystem,
    paths: Sequence[str] | None = None,
) -> list[str]:
    targets = legacy_artifacts(host) if paths is None else tuple(paths)
    removed: list[str] = []
    for logical in targets:
        if logical not in _ALLOWED_PATHS:
            continue
        target = host.path(logical)
        if not target.exists() and not target.is_symlink():
            continue
        try:
            if target.is_symlink() or target.is_file():
                target.unlink()
            elif target.is_dir():
                shutil.rmtree(target)
            else:
                target.unlink()
        except OSError as exc:
            raise BackendError(f"failed to remove legacy artifact {logical}: {exc}") from exc
        removed.append(logical)
    return removed


def reload_udev_rules(
    rule_removed: bool,
    *,
    real_root: bool,
    runner: Callable[..., Any] = subprocess.run,
) -> list[str]:
    if not rule_removed or not real_root:
        return []
    warnings: list[str] = []
    commands = (
        ["udevadm", "control", "--reload-rules"],
        ["udevadm", "trigger", "--subsystem-match=hidraw"],
    )
    for command in commands:
        try:
            result = runner(
                command,
                capture_output=True,
                timeout=5,
                check=False,
            )
        except Exception as exc:
            warnings.append(f"{' '.join(command)} failed: {exc}")
            continue
        returncode = getattr(result, "returncode", 0)
        if returncode not in (0, None):
            warnings.append(f"{' '.join(command)} exited with status {returncode}")
    return warnings
