"""Host filesystem access.

All absolute paths are resolved relative to an optional test root
(``MSI_CENTER_SYSFS_ROOT``). In production the root is ``None`` and paths are
used as-is.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path


class HostSystem:
    def __init__(self, root: Path | None = None) -> None:
        self._root = root

    @property
    def root(self) -> Path | None:
        return self._root

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> HostSystem:
        source = os.environ if env is None else env
        raw = source.get("MSI_CENTER_SYSFS_ROOT", "").strip()
        return cls(Path(raw) if raw else None)

    def path(self, absolute: str | Path) -> Path:
        candidate = Path(absolute)
        if not candidate.is_absolute():
            raise ValueError(f"path must be absolute: {absolute!r}")
        if ".." in candidate.parts:
            raise ValueError(f"path must not contain '..': {absolute!r}")
        if self._root is None:
            return candidate
        return self._root.joinpath(*candidate.parts[1:])

    def read_text(self, absolute: str) -> str | None:
        try:
            return self.path(absolute).read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            return None

    def write_text(self, absolute: str, content: str) -> None:
        path = self.path(absolute)
        # Do not create files: sysfs attributes must already exist; fake roots
        # then catch missing-attribute bugs the same way real sysfs does.
        fd = os.open(path, os.O_WRONLY | os.O_TRUNC)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)

    def read_int(self, absolute: str) -> int | None:
        text = self.read_text(absolute)
        if text is None:
            return None
        try:
            return int(text)
        except ValueError:
            return None

    def exists(self, absolute: str) -> bool:
        try:
            return self.path(absolute).exists()
        except OSError:
            return False

    def is_dir(self, absolute: str) -> bool:
        try:
            return self.path(absolute).is_dir()
        except OSError:
            return False

    def listdir(self, absolute: str) -> list[str]:
        try:
            return sorted(os.listdir(self.path(absolute)))
        except OSError:
            return []
