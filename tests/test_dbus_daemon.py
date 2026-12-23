from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest
from msi_test_helpers import write_text
from msi_trivial_module import RecordingAuthorizer, TrivialModule

from msi_center.backends.host import HostSystem
from msi_center.clients.dbus_client import DaemonClient, _map_error
from msi_center.core.errors import (
    DaemonTimeoutError,
    DaemonUnavailableError,
    NotAuthorizedError,
    UnavailableError,
    ValidationError,
)
from msi_center.core.modules import ModuleRegistry
from msi_center.core.service import DaemonService
from msi_center.daemon.constants import INTERFACE, OBJECT_PATH
from msi_center.daemon.server import DaemonBusServer


@asynccontextmanager
async def _running_daemon(
    bus_address: str,
    root: Path,
    *,
    authorizer: RecordingAuthorizer | None = None,
) -> AsyncIterator[tuple[DaemonService, RecordingAuthorizer]]:
    auth = authorizer or RecordingAuthorizer()
    service = DaemonService(
        host=HostSystem(root=root),
        registry=ModuleRegistry([TrivialModule()]),
        authorizer=auth,
    )
    server = DaemonBusServer(service, bus_address=bus_address)
    await server.start()
    try:
        yield service, auth
    finally:
        await server.stop()


async def _wait_for(predicate: Callable[[], bool], timeout: float = 2.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not predicate():
        if loop.time() > deadline:
            raise AssertionError("timed out waiting for condition")
        await asyncio.sleep(0.01)


def test_dbus_full_api_roundtrip(private_bus: str, reference_root: Path) -> None:
    async def scenario() -> None:
        async with _running_daemon(private_bus, reference_root) as (service, auth):
            client = await DaemonClient.connect(private_bus)
            try:
                info = await client.get_info()
                assert info["api_version"] == "1"
                assert info["product_name"] == "Katana 15 B12VGK"
                assert info["profile"] == "MS-1585"

                status = await client.get_status()
                assert status["device"]["board_name"] == "MS-1585"
                assert status["batteries"][0]["name"] == "BAT1"

                modules = await client.list_modules()
                assert modules[0]["id"] == "trivial"
                assert modules[0]["status"] == "available"

                schema = await client.get_schema("trivial")
                assert [item["key"] for item in schema["settings"]] == [
                    "value",
                    "enabled",
                    "ec_curve",
                ]
                initial_state = {"value": 5, "enabled": False, "ec_curve": []}
                assert await client.get_state("trivial") == initial_state
                assert await client.get_all_states() == {"trivial": initial_state}

                profiles = await client.list_profiles()
                assert [profile["name"] for profile in profiles] == ["balanced", "quiet", "max"]
                assert (await client.get_profile("quiet"))["builtin"] is True

                saved = await client.save_profile(
                    "gaming", {"modules": {"trivial": {"value": 7}}}
                )
                assert saved["name"] == "gaming"
                assert auth.calls[-1] == ("org.msicenter.profiles", client.unique_name)

                applied_profile = await client.apply_profile("gaming", {})
                assert applied_profile["profile"] == "gaming"
                assert applied_profile["results"]["trivial"]["applied"] == {"value": 7}
                assert auth.calls[-1] == ("org.msicenter.apply", client.unique_name)

                assert await client.delete_profile("gaming") == {"deleted": "gaming"}
                assert auth.calls[-1] == ("org.msicenter.profiles", client.unique_name)

                rules = await client.set_auto_switch({"on_ac": "balanced"})
                assert rules == {"on_ac": "balanced"}
                assert await client.get_auto_switch() == {"on_ac": "balanced"}

                restore = await client.set_boot_restore(
                    {"profile": "quiet", "modules": {"trivial": {"value": 2}}}
                )
                assert restore == {
                    "profile": "quiet",
                    "modules": {"trivial": {"value": 2}},
                }
                assert await client.get_boot_restore() == restore

                doctor = await client.doctor(include_dump=False)
                codes = {finding["code"] for finding in doctor["findings"]}
                assert "msi_ec_unsupported_firmware" in codes
                doctor_dump = await client.doctor(include_dump=True)
                assert "dump" in doctor_dump
                assert "TOPSECRET" not in json.dumps(doctor_dump)

                rescan = await client.rescan()
                assert rescan["changed"] is False

                result = await client.apply("trivial", {"value": 8}, {"save": True})
                assert result["applied"] == {"value": 8}
                assert result["read_back"] == {"value": 8, "enabled": False, "ec_curve": []}
                assert result["verification"] == "read_back"
                assert auth.calls[-1] == ("org.msicenter.apply", client.unique_name)
                assert service.get_state("trivial")["value"] == 8

                state = json.loads((reference_root / "var/lib/msi-center/state.json").read_text())
                assert state["modules"]["trivial"] == {"value": 8}

                with pytest.raises(UnavailableError):
                    await client.get_schema("missing")
                with pytest.raises(ValidationError):
                    await client.apply("trivial", {"value": 1000})
                with pytest.raises(ValidationError):
                    await client.save_profile("quiet", {"modules": {}})
                with pytest.raises(ValidationError):
                    await client._call("Apply", "sss", ["trivial", "{broken", "{}"])
            finally:
                await client.close()

    asyncio.run(scenario())


def test_dbus_signals_and_sender_passed_to_polkit(
    private_bus: str, reference_root: Path
) -> None:
    async def scenario() -> None:
        async with _running_daemon(private_bus, reference_root) as (_service, auth):
            client = await DaemonClient.connect(private_bus)
            events: list[tuple[str, list[Any]]] = []
            await client.add_signal_handler(lambda member, args: events.append((member, args)))
            try:
                result = await client.apply("trivial", {"value": 9})
                assert result["applied"] == {"value": 9}
                assert auth.calls == [("org.msicenter.apply", client.unique_name)]

                await _wait_for(
                    lambda: any(member == "ModuleStateChanged" for member, _ in events)
                )
                state_event = next(
                    args for member, args in events if member == "ModuleStateChanged"
                )
                assert state_event[0] == "trivial"
                assert json.loads(state_event[1]) == {
                    "value": 9,
                    "enabled": False,
                    "ec_curve": [],
                }

                await client.save_profile("work", {"modules": {"trivial": {"value": 1}}})
                await client.apply_profile("work", {})
                await _wait_for(
                    lambda: ("ActiveProfileChanged", ["work"]) in events
                )

                write_text(reference_root, "/sys/class/dmi/id/product_name", "Changed Name\n")
                rescan = await client.rescan()
                assert rescan["changed"] is True
                await _wait_for(lambda: ("DeviceChanged", []) in events)
            finally:
                await client.close()

    asyncio.run(scenario())


def test_dbus_polkit_deny_blocks_apply(private_bus: str, reference_root: Path) -> None:
    async def scenario() -> None:
        auth = RecordingAuthorizer(allowed=False)
        async with _running_daemon(private_bus, reference_root, authorizer=auth) as (service, _):
            client = await DaemonClient.connect(private_bus)
            try:
                with pytest.raises(NotAuthorizedError, match="polkit action denied"):
                    await client.apply("trivial", {"value": 9})
                assert auth.calls == [("org.msicenter.apply", client.unique_name)]
                assert service.get_state("trivial")["value"] == 5
                assert not (reference_root / "var/lib/msi-center/state.json").exists()
            finally:
                await client.close()

    asyncio.run(scenario())


def test_dbus_client_reports_missing_daemon_with_systemd_hint(private_bus: str) -> None:
    async def scenario() -> None:
        client = await DaemonClient.connect(private_bus)
        try:
            with pytest.raises(DaemonUnavailableError) as exc_info:
                await client.get_info()
            assert "systemctl enable --now msi-centered" in str(exc_info.value)
        finally:
            await client.close()

        with pytest.raises(DaemonUnavailableError) as exc_info:
            await DaemonClient.connect("unix:path=/nonexistent/msi-center-bus.sock")
        assert "systemctl enable --now msi-centered" in str(exc_info.value)

    asyncio.run(scenario())


def test_client_ignores_spoofed_signals_from_other_senders(
    private_bus: str, reference_root: Path
) -> None:
    from dbus_fast import Message, MessageType
    from dbus_fast.aio import MessageBus

    async def scenario() -> None:
        async with _running_daemon(private_bus, reference_root):
            client = await DaemonClient.connect(private_bus)
            attacker = await MessageBus(bus_address=private_bus).connect()
            events: list[tuple[str, list[Any]]] = []
            await client.add_signal_handler(lambda member, args: events.append((member, args)))
            try:
                spoof = Message(
                    message_type=MessageType.SIGNAL,
                    destination=client.unique_name,
                    path=OBJECT_PATH,
                    interface=INTERFACE,
                    member="ModuleStateChanged",
                    signature="ss",
                    body=["trivial", "{}"],
                )
                await attacker.send(spoof)
                await asyncio.sleep(0.1)
                assert events == []
            finally:
                attacker.disconnect()
                await client.close()

    asyncio.run(scenario())


def test_dbus_wire_errors_and_limits(private_bus: str, reference_root: Path) -> None:
    from msi_center.core.errors import BackendError

    async def scenario() -> None:
        async with _running_daemon(private_bus, reference_root):
            client = await DaemonClient.connect(private_bus)
            try:
                with pytest.raises(ValidationError):
                    await client._call("GetInfo", "s", ["unexpected"])
                with pytest.raises(BackendError):
                    await client._call("NoSuchMethod")
                with pytest.raises(ValidationError):
                    await client._call("Apply", "sss", ["trivial", '{"value": NaN}', "{}"])
                oversized = '{"value": 1' + " " * 70000 + "}"
                with pytest.raises(ValidationError):
                    await client._call("Apply", "sss", ["trivial", oversized, "{}"])
                assert client.unique_name
            finally:
                await client.close()

    asyncio.run(scenario())


def test_decode_json_caps_and_rejects_non_finite_or_deep_inputs() -> None:
    from msi_center.daemon.server import _decode_json

    for bad in (
        "NaN",
        "Infinity",
        "-Infinity",
        '{"value": 1' + " " * 70000 + "}",
        "[" * 2000 + "]" * 2000,
    ):
        with pytest.raises(ValidationError):
            _decode_json(bad, "patch")
    with pytest.raises(ValidationError):
        _decode_json(5, "patch")
    assert _decode_json('{"a": 1}', "patch") == {"a": 1}


def test_decode_json_depth_limit_does_not_depend_on_interpreter_recursion() -> None:
    from msi_center.daemon.server import MAX_JSON_DEPTH, _decode_json

    def nested(depth: int) -> str:
        return "[" * depth + "]" * depth

    assert isinstance(_decode_json(nested(MAX_JSON_DEPTH), "patch"), list)
    for bad in (nested(MAX_JSON_DEPTH + 1), '{"a":' * 40 + "1" + "}" * 40):
        with pytest.raises(ValidationError, match="nesting"):
            _decode_json(bad, "patch")


def test_deeply_nested_profile_toml_is_a_validation_error() -> None:
    from msi_center.core.stores import _parse_profile_toml

    with pytest.raises(ValidationError):
        _parse_profile_toml("a = " + "[" * 5000 + "]" * 5000)


def test_client_timeout_is_distinct_and_access_denied_maps_to_not_authorized() -> None:
    class _NeverBus:
        async def call(self, msg: Any) -> Any:
            await asyncio.sleep(1)

    client = DaemonClient(_NeverBus())  # type: ignore[arg-type]
    with pytest.raises(DaemonTimeoutError):
        asyncio.run(client._call("GetInfo", timeout=0.01))
    assert isinstance(
        _map_error("org.freedesktop.DBus.Error.AccessDenied", "denied"),
        NotAuthorizedError,
    )
