"""HID transport abstraction and lazy hidapi implementation for Lighting."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol

from msi_center.core.errors import BackendError
from msi_center.modules.lighting import protocol


class HidTransport(Protocol):
    def send_feature_report(self, data: bytes) -> int | None: ...

    def close(self) -> None: ...


TransportFactory = Callable[[int, int], HidTransport]


class HidApiTransport:
    def __init__(self, device: Any) -> None:
        self._device = device

    def send_feature_report(self, data: bytes) -> int | None:
        result = self._device.send_feature_report(bytes(data))
        if isinstance(result, int) and result < 0:
            raise OSError("hidapi send_feature_report failed")
        # Legacy msi-katana-rgb performs a best-effort feature read after every
        # write; some Mystic Light firmware drops/desyncs reports without it.
        try:
            self._device.get_feature_report(
                protocol.REPORT_ID_READ,
                protocol.PACKET_SIZE,
            )
        except Exception:
            pass
        if isinstance(result, int):
            return result
        return None

    def close(self) -> None:
        try:
            self._device.close()
        except Exception:
            pass


def open_hidapi_transport(vendor_id: int, product_id: int) -> HidTransport:
    try:
        import hid  # type: ignore[import-not-found]  # optional runtime dependency
    except ImportError as exc:
        raise BackendError(
            "hidapi is not installed; install python-hidapi / hidapi for Lighting control"
        ) from exc
    device = hid.device()
    try:
        device.open(vendor_id, product_id)
        try:
            device.set_nonblocking(True)
        except Exception:
            pass
    except Exception as exc:
        try:
            device.close()
        except Exception:
            pass
        raise BackendError(
            f"failed to open MSI RGB HID device {vendor_id:04x}:{product_id:04x}: {exc}"
        ) from exc
    return HidApiTransport(device)
