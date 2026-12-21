"""Single-instance daemon lock (/run/msi-center/daemon.lock)."""

from __future__ import annotations

import fcntl
import os
from pathlib import Path
from typing import TextIO

from msi_center.backends.host import HostSystem
from msi_center.core.errors import BackendError

_LOCK_PATH = "/run/msi-center/daemon.lock"


class InstanceLock:
    def __init__(self, host: HostSystem, lock_path: str = _LOCK_PATH) -> None:
        self._path: Path = host.path(lock_path)
        self._handle: TextIO | None = None

    @property
    def path(self) -> Path:
        return self._path

    def acquire(self) -> None:
        if self._handle is not None:
            return
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            handle = self._path.open("a+", encoding="utf-8")
        except OSError as exc:
            raise BackendError(f"cannot open daemon lock {self._path}: {exc}") from exc
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            handle.close()
            raise BackendError("another msi-centered instance is already running") from exc
        except OSError as exc:
            handle.close()
            raise BackendError(f"cannot acquire daemon lock {self._path}: {exc}") from exc
        try:
            handle.seek(0)
            handle.truncate()
            handle.write(str(os.getpid()))
            handle.flush()
        except OSError:
            pass
        self._handle = handle

    def release(self) -> None:
        if self._handle is None:
            return
        handle = self._handle
        self._handle = None
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            handle.close()

    def __enter__(self) -> InstanceLock:
        self.acquire()
        return self

    def __exit__(self, *exc: object) -> None:
        self.release()
