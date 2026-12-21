from __future__ import annotations

import sys
from typing import Any

import pytest

from msi_center.core.errors import BackendError
from msi_center.modules.lighting import driver


class FakeHidDevice:
    def __init__(self) -> None:
        self.opened: list[tuple[int, int]] = []
        self.sent: list[bytes] = []
        self.reads: list[tuple[int, int]] = []
        self.nonblocking: list[bool] = []
        self.closed = False
        self.send_result: int | Exception = 64
        self.read_error: Exception | None = None
        self.open_error: Exception | None = None

    def open(self, vendor_id: int, product_id: int) -> None:
        if self.open_error is not None:
            raise self.open_error
        self.opened.append((vendor_id, product_id))

    def set_nonblocking(self, value: bool) -> None:
        self.nonblocking.append(value)

    def send_feature_report(self, data: bytes) -> int:
        self.sent.append(bytes(data))
        if isinstance(self.send_result, Exception):
            raise self.send_result
        return self.send_result

    def get_feature_report(self, report_id: int, size: int) -> list[int]:
        self.reads.append((report_id, size))
        if self.read_error is not None:
            raise self.read_error
        return [0] * size

    def close(self) -> None:
        self.closed = True


def test_hid_api_transport_sends_then_reads_handshake_and_ignores_read_error() -> None:
    device = FakeHidDevice()
    transport = driver.HidApiTransport(device)
    packet = bytes([2, 1, 15]) + bytes(61)
    assert transport.send_feature_report(packet) == 64
    assert device.sent == [packet]
    assert device.reads == [(1, 64)]

    device.send_result = -1
    with pytest.raises(OSError):
        transport.send_feature_report(packet)
    assert len(device.reads) == 1

    device.send_result = 64
    device.read_error = OSError("not supported")
    assert transport.send_feature_report(packet) == 64
    assert len(device.reads) == 2

    device.close = lambda: (_ for _ in ()).throw(OSError("close failed"))  # type: ignore[method-assign]
    transport.close()


def test_open_hidapi_transport_uses_fake_hid_module(monkeypatch) -> None:
    device = FakeHidDevice()

    class FakeHidModule:
        @staticmethod
        def device() -> FakeHidDevice:
            return device

    monkeypatch.setitem(sys.modules, "hid", FakeHidModule)
    transport = driver.open_hidapi_transport(0x1462, 0x1601)
    assert device.opened == [(0x1462, 0x1601)]
    assert device.nonblocking == [True]
    assert isinstance(transport, driver.HidApiTransport)
    transport.close()
    assert device.closed is True


def test_open_hidapi_transport_reports_missing_dependency_and_open_failure(
    monkeypatch,
) -> None:
    monkeypatch.setitem(sys.modules, "hid", None)
    with pytest.raises(BackendError, match="hidapi is not installed"):
        driver.open_hidapi_transport(0x1462, 0x1601)

    device = FakeHidDevice()
    device.open_error = OSError("permission denied")

    class FailingHidModule:
        @staticmethod
        def device() -> FakeHidDevice:
            return device

    monkeypatch.setitem(sys.modules, "hid", FailingHidModule)
    with pytest.raises(BackendError, match="failed to open MSI RGB HID device"):
        driver.open_hidapi_transport(0x1462, 0x1601)
    assert device.closed is True


def test_hid_api_transport_accepts_none_result() -> None:
    class NoneDevice(FakeHidDevice):
        def send_feature_report(self, data: bytes) -> Any:
            self.sent.append(bytes(data))
            return None

    device = NoneDevice()
    transport = driver.HidApiTransport(device)
    assert transport.send_feature_report(bytes([2, 1])) is None
    assert device.reads == [(1, 64)]
