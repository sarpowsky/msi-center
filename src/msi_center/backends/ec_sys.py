"""Read-only probe of ec_sys load state and write_support configuration."""

from __future__ import annotations

import os

from msi_center.backends.host import HostSystem
from msi_center.backends.modules import is_module_loaded
from msi_center.core.errors import BackendError
from msi_center.core.models import EcSysInfo

_TRUTHY = {"1", "y", "yes", "true", "on"}
EC_IO_PATH = "/sys/kernel/debug/ec/ec0/io"
_EC_SPACE = 256


def _effective_modprobe_files(host: HostSystem) -> list[tuple[str, str]]:
    """Return (logical_path, text) pairs with /etc shadowing /usr/lib by basename."""
    effective: dict[str, tuple[str, str]] = {}
    for base, shadows in (("/usr/lib/modprobe.d", False), ("/etc/modprobe.d", True)):
        for entry in host.listdir(base):
            if not entry.endswith(".conf"):
                continue
            text = host.read_text(f"{base}/{entry}")
            if text is None:
                continue
            if shadows or entry not in effective:
                effective[entry] = (f"{base}/{entry}", text)
    return [effective[name] for name in sorted(effective)]


def _modprobe_write_support(host: HostSystem) -> tuple[bool, tuple[str, ...]]:
    configured = False
    effective_paths: list[str] = []
    for logical_path, text in _effective_modprobe_files(host):
        values: list[bool] = []
        for raw_line in text.splitlines():
            line = raw_line.split("#", 1)[0].strip()
            parts = line.split()
            if len(parts) < 3 or parts[0] != "options":
                continue
            if parts[1].replace("-", "_") != "ec_sys":
                continue
            for token in parts[2:]:
                if token.startswith("write_support="):
                    raw_value = token.split("=", 1)[1].strip().lower()
                    values.append(raw_value in _TRUTHY)
        for setting in values:
            configured = setting
            if setting:
                if logical_path not in effective_paths:
                    effective_paths.append(logical_path)
            else:
                effective_paths.clear()
    return configured, tuple(effective_paths)


def _validate_ec_offset(offset: int) -> int:
    if (
        isinstance(offset, bool)
        or not isinstance(offset, int)
        or not 0 <= offset < _EC_SPACE
    ):
        raise ValueError(f"EC offset must be an integer 0..255: {offset!r}")
    return offset


def _validate_ec_byte(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 255:
        raise ValueError(f"EC value must be an integer 0..255: {value!r}")
    return value


class EcSysFanCurveBackend:
    """Bounded byte access to ec_sys' io file for board-profiled fan curves only."""

    def __init__(self, host: HostSystem) -> None:
        self._path = host.path(EC_IO_PATH)

    def read_bytes(self, offset: int, length: int) -> bytes | None:
        _validate_ec_offset(offset)
        if (
            isinstance(length, bool)
            or not isinstance(length, int)
            or not 1 <= length <= _EC_SPACE - offset
        ):
            raise ValueError(f"invalid EC read length: {length!r}")
        try:
            fd = os.open(self._path, os.O_RDONLY)
            try:
                os.lseek(fd, offset, os.SEEK_SET)
                chunks: list[bytes] = []
                remaining = length
                while remaining > 0:
                    chunk = os.read(fd, remaining)
                    if not chunk:
                        break
                    chunks.append(chunk)
                    remaining -= len(chunk)
            finally:
                os.close(fd)
        except OSError:
            return None
        return b"".join(chunks)

    def read_byte(self, offset: int) -> int | None:
        data = self.read_bytes(offset, 1)
        if not data:
            return None
        return data[0]

    def write_bytes(self, offset: int, data: bytes) -> None:
        _validate_ec_offset(offset)
        if not isinstance(data, (bytes, bytearray)):
            raise ValueError("EC write data must be bytes")
        payload = bytes(data)
        if not payload or offset + len(payload) > _EC_SPACE:
            raise ValueError("EC write must stay within the 256-byte space")
        try:
            fd = os.open(self._path, os.O_WRONLY)
            try:
                os.lseek(fd, offset, os.SEEK_SET)
                view = memoryview(payload)
                while view:
                    written = os.write(fd, view)
                    if written <= 0:
                        raise OSError("short EC write")
                    view = view[written:]
            finally:
                os.close(fd)
        except OSError as exc:
            raise BackendError(f"ec_sys write failed at offset {offset}: {exc}") from exc

    def write_byte(self, offset: int, value: int) -> None:
        _validate_ec_offset(offset)
        _validate_ec_byte(value)
        self.write_bytes(offset, bytes([value]))


def probe_ec_sys(host: HostSystem) -> EcSysInfo:
    loaded = is_module_loaded(host, "ec_sys")
    raw = host.read_text("/sys/module/ec_sys/parameters/write_support")
    write_support: bool | None = None
    if raw is not None:
        write_support = raw.strip().lower() in _TRUTHY
    configured, config_files = _modprobe_write_support(host)
    return EcSysInfo(
        loaded=loaded,
        write_support=write_support,
        write_support_configured=configured,
        write_support_config_files=config_files,
    )
