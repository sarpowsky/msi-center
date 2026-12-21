from __future__ import annotations

import asyncio
from typing import Any

from dbus_fast import Message, MessageType
from dbus_fast.aio import MessageBus

from msi_center.daemon.polkit import PolkitAuthorizer


class _FakeReply:
    def __init__(
        self,
        message_type: MessageType,
        body: list[Any] | None = None,
        error_name: str | None = None,
    ) -> None:
        self.message_type = message_type
        self.body = body or []
        self.error_name = error_name


class _FakeBus:
    def __init__(self, reply: _FakeReply) -> None:
        self._reply = reply
        self.calls: list[Message] = []

    async def call(self, msg: Message) -> _FakeReply:
        self.calls.append(msg)
        return self._reply


def test_polkit_authorizer_builds_check_authorization_and_allows() -> None:
    bus = _FakeBus(_FakeReply(MessageType.METHOD_RETURN, [(True, False, {})]))
    auth = PolkitAuthorizer(bus, bus_name="org.freedesktop.PolicyKit1")  # type: ignore[arg-type]

    assert asyncio.run(auth.check("org.msicenter.apply", ":1.42")) is True
    assert len(bus.calls) == 1
    msg = bus.calls[0]
    assert msg.destination == "org.freedesktop.PolicyKit1"
    assert msg.path == "/org/freedesktop/PolicyKit1/Authority"
    assert msg.interface == "org.freedesktop.PolicyKit1.Authority"
    assert msg.member == "CheckAuthorization"
    assert msg.signature == "(sa{sv})sa{ss}us"
    subject, action, details, flags, cancellation_id = msg.body
    assert subject[0] == "system-bus-name"
    assert subject[1]["name"].value == ":1.42"
    assert action == "org.msicenter.apply"
    assert details == {}
    assert flags == 1
    assert isinstance(cancellation_id, str) and len(cancellation_id) >= 16


def test_polkit_authorizer_rejects_invalid_senders_without_bus_call() -> None:
    bus = _FakeBus(_FakeReply(MessageType.METHOD_RETURN, [(True, False, {})]))
    auth = PolkitAuthorizer(bus)  # type: ignore[arg-type]
    for sender in ("", "org.example.NotUnique", ":"):
        assert asyncio.run(auth.check("org.msicenter.apply", sender)) is False
    assert bus.calls == []


def test_polkit_authorizer_denies_false_challenge_and_errors() -> None:
    for reply in (
        _FakeReply(MessageType.METHOD_RETURN, [(False, False, {})]),
        _FakeReply(MessageType.METHOD_RETURN, [(False, True, {"polkit.message": "auth"})]),
        _FakeReply(MessageType.METHOD_RETURN, [(1, False, {})]),
        _FakeReply(MessageType.METHOD_RETURN, ["yes"]),
        _FakeReply(MessageType.ERROR, ["no polkit"], "org.freedesktop.DBus.Error.ServiceUnknown"),
        _FakeReply(MessageType.SIGNAL, [(True, False, {})]),
        _FakeReply(MessageType.METHOD_RETURN, []),
    ):
        auth = PolkitAuthorizer(_FakeBus(reply))  # type: ignore[arg-type]
        assert asyncio.run(auth.check("org.msicenter.apply", ":1.42")) is False


def test_polkit_authorizer_timeout_cancels_check_and_denies() -> None:
    class _SlowBus:
        def __init__(self) -> None:
            self.calls: list[Message] = []

        async def call(self, msg: Message) -> _FakeReply:
            self.calls.append(msg)
            if msg.member == "CheckAuthorization":
                await asyncio.sleep(1)
                return _FakeReply(MessageType.METHOD_RETURN, [(True, False, {})])
            return _FakeReply(MessageType.METHOD_RETURN, [])

    bus = _SlowBus()
    auth = PolkitAuthorizer(bus, timeout=0.01)  # type: ignore[arg-type]
    assert asyncio.run(auth.check("org.msicenter.apply", ":1.42")) is False
    assert [msg.member for msg in bus.calls] == [
        "CheckAuthorization",
        "CancelCheckAuthorization",
    ]
    assert bus.calls[0].body[4] == bus.calls[1].body[0]


def test_polkit_authorizer_over_private_bus(private_bus: str) -> None:
    async def scenario() -> None:
        server = await MessageBus(bus_address=private_bus).connect()
        client = await MessageBus(bus_address=private_bus).connect()
        await server.request_name("org.freedesktop.PolicyKit1")
        requests: list[Message] = []

        async def handle(msg: Message) -> None:
            requests.append(msg)
            if msg.member == "CheckAuthorization":
                await server.send(
                    Message.new_method_return(msg, "(bba{ss})", [(True, False, {})])
                )
            elif msg.member == "CancelCheckAuthorization":
                await server.send(Message.new_method_return(msg, ""))

        def on_message(msg: Message) -> bool:
            if msg.message_type == MessageType.METHOD_CALL and msg.member in {
                "CheckAuthorization",
                "CancelCheckAuthorization",
            }:
                asyncio.create_task(handle(msg))
                return True
            return False

        server.add_message_handler(on_message)
        try:
            auth = PolkitAuthorizer(client, timeout=1.0)
            assert await auth.check("org.msicenter.apply", ":1.42") is True
            assert len(requests) == 1
            assert requests[0].member == "CheckAuthorization"
            subject, action, _details, flags, cancellation_id = requests[0].body
            assert subject[0] == "system-bus-name"
            assert subject[1]["name"].value == ":1.42"
            assert action == "org.msicenter.apply"
            assert flags == 1
            assert cancellation_id
        finally:
            server.disconnect()
            client.disconnect()

    asyncio.run(scenario())
