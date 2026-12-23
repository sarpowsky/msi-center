"""How busy and how full this computer is (no Qt imports).

The GUI reads this itself: it needs no privileges and no hardware access, so it does not
belong in the daemon.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from msi_center.backends.host import HostSystem


@dataclass(frozen=True)
class Usage:
    """Sizes are in bytes; ``None`` means there is no reading."""

    cpu_percent: float | None = None
    memory_used: int | None = None
    memory_total: int | None = None
    disk_used: int | None = None
    disk_total: int | None = None

    @property
    def memory_percent(self) -> float | None:
        return _percent(self.memory_used, self.memory_total)

    @property
    def disk_percent(self) -> float | None:
        return _percent(self.disk_used, self.disk_total)


def _percent(used: int | None, total: int | None) -> float | None:
    return 100 * used / total if used is not None and total else None


def _home_file_system() -> os.statvfs_result:
    return os.statvfs(Path.home())


class UsageReader:
    def __init__(
        self,
        host: HostSystem | None = None,
        disk: Callable[[], Any] = _home_file_system,
    ) -> None:
        self._host = host or HostSystem.from_env()
        self._disk = disk
        self._ticks: tuple[int, int] | None = None

    def read(self) -> Usage:
        memory_used, memory_total = self._memory()
        disk_used, disk_total = self._storage()
        return Usage(self._cpu(), memory_used, memory_total, disk_used, disk_total)

    def _cpu(self) -> float | None:
        """The share of time not idle since the last call."""
        fields = (self._host.read_text("/proc/stat") or "").partition("\n")[0].split()
        try:
            # Guest time, after the first eight, is already counted as user time.
            times = [int(item) for item in fields[1:9]]
        except ValueError:
            return None
        if len(times) < 5:
            return None
        total, idle = sum(times), times[3] + times[4]
        before, self._ticks = self._ticks, (total, idle)
        if before is None or total <= before[0]:
            return None
        busy = 1 - (idle - before[1]) / (total - before[0])
        return 100 * min(max(busy, 0.0), 1.0)

    def _memory(self) -> tuple[int | None, int | None]:
        sizes: dict[str, int] = {}
        for line in (self._host.read_text("/proc/meminfo") or "").splitlines():
            name, _, rest = line.partition(":")
            if name in ("MemTotal", "MemAvailable"):
                number = rest.split()[:1]
                if number and number[0].isdigit():
                    sizes[name] = int(number[0]) * 1024
        if len(sizes) < 2:
            return None, None
        # Caches can be given back at any time, so they do not count as used.
        return sizes["MemTotal"] - sizes["MemAvailable"], sizes["MemTotal"]

    def _storage(self) -> tuple[int | None, int | None]:
        try:
            disk = self._disk()
        except OSError:
            return None, None
        used = (disk.f_blocks - disk.f_bfree) * disk.f_frsize
        return used, used + disk.f_bavail * disk.f_frsize
