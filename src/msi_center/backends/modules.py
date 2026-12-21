"""Kernel module helpers: load state, modules-load.d, module files, versions."""

from __future__ import annotations

import re
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

from msi_center.backends.host import HostSystem
from msi_center.core.models import ModuleFile

_KERNEL_RELEASE_ALLOWED = re.compile(r"^[0-9A-Za-z._+-]+$")
_MODULE_LAYOUTS = (
    ("updates/dkms", "dkms"),
    ("updates", "updates"),
    ("extra", "extra"),
    ("extramodules", "extramodules"),
    ("kernel/drivers/platform/x86", "in_tree"),
)
ModinfoRunner = Callable[[list[str]], str | None]


def _normalize(module_name: str) -> str:
    return module_name.replace("-", "_")


def _safe_kernel_release(kernel_release: str) -> bool:
    return (
        _KERNEL_RELEASE_ALLOWED.fullmatch(kernel_release) is not None
        and ".." not in kernel_release
        and "/" not in kernel_release
    )


def is_module_loaded(host: HostSystem, module_name: str) -> bool:
    normalized = _normalize(module_name)
    if host.is_dir(f"/sys/module/{normalized}"):
        return True
    text = host.read_text("/proc/modules")
    if text is None:
        return False
    for line in text.splitlines():
        parts = line.split()
        if parts and parts[0] == normalized:
            return True
    return False


def modules_load_names(host: HostSystem) -> set[str]:
    names: set[str] = set()
    for base in ("/etc/modules-load.d", "/usr/lib/modules-load.d"):
        for entry in host.listdir(base):
            if not entry.endswith(".conf"):
                continue
            text = host.read_text(f"{base}/{entry}")
            if text is None:
                continue
            for raw_line in text.splitlines():
                line = raw_line.split("#", 1)[0].strip()
                if line:
                    names.add(_normalize(line))
    return names


def find_module_file(
    host: HostSystem,
    module_name: str,
    kernel_release: str,
) -> ModuleFile | None:
    if not _safe_kernel_release(kernel_release):
        return None
    hyphen_name = module_name.replace("_", "-")
    underscore_name = module_name.replace("-", "_")
    names = {hyphen_name, underscore_name}

    def matches(entry: str) -> bool:
        return any(
            entry == f"{name}.ko" or entry.startswith(f"{name}.ko.") for name in names
        )

    for modules_base in ("/lib/modules", "/usr/lib/modules"):
        release_base = f"{modules_base}/{kernel_release}"
        for subdir, source in _MODULE_LAYOUTS:
            directory = f"{release_base}/{subdir}"
            for entry in host.listdir(directory):
                if matches(entry):
                    return ModuleFile(logical_path=f"{directory}/{entry}", source=source)
    return None


def _run_modinfo_default(argv: list[str]) -> str | None:
    binary = "/usr/bin/modinfo"
    if not Path(binary).is_file():
        binary = shutil.which("modinfo") or ""
    if not binary:
        return None
    try:
        result = subprocess.run(
            [binary, *argv],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.strip() or None


def read_module_version(
    host: HostSystem,
    module_name: str,
    module_file: ModuleFile | None,
    *,
    modinfo_runner: ModinfoRunner | None = None,
) -> str | None:
    normalized = _normalize(module_name)
    version = host.read_text(f"/sys/module/{normalized}/version")
    if version:
        return version
    if module_file is None:
        return None
    module_path = host.path(module_file.logical_path)
    try:
        if not module_path.is_file() or module_path.stat().st_size == 0:
            return None
    except OSError:
        return None
    if modinfo_runner is None:
        # Never execute host binaries when inspecting a fake/test root.
        if host.root is not None:
            return None
        modinfo_runner = _run_modinfo_default
    version = modinfo_runner(["-F", "version", str(module_path)])
    if not version:
        return None
    return version.strip() or None
