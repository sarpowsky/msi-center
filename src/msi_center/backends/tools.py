"""Detection of installed/running tools that may conflict with msi-center."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from msi_center.backends.host import HostSystem
from msi_center.core.models import ToolStatus


@dataclass(frozen=True)
class ToolSpec:
    name: str
    binaries: tuple[str, ...]
    process_names: tuple[str, ...]


_TOOL_SPECS: dict[str, ToolSpec] = {
    "mcontrolcenter": ToolSpec("mcontrolcenter", ("mcontrolcenter",), ("mcontrolcenter",)),
    "isw": ToolSpec("isw", ("isw",), ("isw",)),
    "openrgb": ToolSpec("openrgb", ("openrgb",), ("openrgb",)),
    "msi-perkeyrgb": ToolSpec(
        "msi-perkeyrgb", ("msi-perkeyrgb",), ("msi-perkeyrgb",)
    ),
    "tlp": ToolSpec("tlp", ("tlp",), ("tlp",)),
    "power-profiles-daemon": ToolSpec(
        "power-profiles-daemon",
        ("power-profiles-daemon", "powerprofilesctl"),
        ("power-profiles-daemon", "power-profiles-"),
    ),
}

_BINARY_DIRS = ("/usr/bin", "/usr/sbin", "/bin", "/sbin", "/usr/lib", "/usr/libexec")


def _spec_for(name: str) -> ToolSpec:
    return _TOOL_SPECS.get(name) or ToolSpec(name, (name,), (name,))


def _find_binary(host: HostSystem, binaries: tuple[str, ...]) -> str | None:
    for binary in binaries:
        for directory in _BINARY_DIRS:
            logical = f"{directory}/{binary}"
            if host.exists(logical):
                return logical
    return None


def _running_processes(host: HostSystem) -> set[str]:
    names: set[str] = set()
    for entry in host.listdir("/proc"):
        if not entry.isdigit():
            continue
        comm = host.read_text(f"/proc/{entry}/comm")
        if comm:
            names.add(comm)
    return names


def probe_tools(host: HostSystem, names: Sequence[str]) -> tuple[ToolStatus, ...]:
    processes = _running_processes(host)
    statuses: list[ToolStatus] = []
    for name in names:
        spec = _spec_for(name)
        binary = _find_binary(host, spec.binaries)
        installed = binary is not None
        running = any(process in processes for process in spec.process_names)
        statuses.append(
            ToolStatus(
                name=name,
                installed=installed,
                running=running,
                binary=binary,
            )
        )
    return tuple(statuses)
