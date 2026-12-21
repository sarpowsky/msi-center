from __future__ import annotations

import asyncio
import signal
import time
from pathlib import Path
from typing import Any

import pytest
from dbus_fast import Message, MessageType
from msi_test_helpers import write_text

from msi_center.backends.host import HostSystem
from msi_center.clients.dbus_client import DaemonClient
from msi_center.core.errors import BackendError
from msi_center.daemon.events import LogindWatcher, UdevWatcher
from msi_center.daemon.lock import InstanceLock


def test_instance_lock_excludes_second_instance_and_releases(tmp_path: Path) -> None:
    host = HostSystem(root=tmp_path)
    first = InstanceLock(host)
    assert first.path == tmp_path / "run/msi-center/daemon.lock"
    first.acquire()
    second = InstanceLock(host)
    with pytest.raises(BackendError, match="already running"):
        second.acquire()
    first.release()
    second.acquire()
    second.release()


def test_udev_watcher_triggers_on_watched_subsystems_and_stops() -> None:
    class Event:
        def __init__(self, subsystem: str) -> None:
            self.subsystem = subsystem

    class FakeMonitor:
        def __init__(self, events: list[Event]) -> None:
            self._events = list(events)

        def poll(self, timeout: float | None = None) -> Any:
            if self._events:
                return self._events.pop(0)
            time.sleep(min(timeout or 0.01, 0.01))
            return None

    calls: list[float] = []
    monitor = FakeMonitor(
        [Event("hidraw"), Event("usb"), Event("net"), Event("power_supply")]
    )
    watcher = UdevWatcher(
        lambda: calls.append(time.monotonic()),
        monitor_factory=lambda: monitor,
        poll_timeout=0.01,
    )
    watcher.start()
    deadline = time.time() + 2.0
    while len(calls) < 3 and time.time() < deadline:
        time.sleep(0.01)
    watcher.stop()
    assert len(calls) == 3


class _FakeReply:
    def __init__(self, body: list[Any] | None = None) -> None:
        self.message_type = MessageType.METHOD_RETURN
        self.body = body or []
        self.error_name: str | None = None


class _FakeBus:
    def __init__(self) -> None:
        self.calls: list[Message] = []
        self.handlers: list[Any] = []

    async def call(self, msg: Message) -> _FakeReply:
        self.calls.append(msg)
        if msg.member == "GetNameOwner":
            return _FakeReply([":1.42"])
        return _FakeReply([])

    def add_message_handler(self, handler: Any) -> None:
        self.handlers.append(handler)


def _signal(
    sender: str,
    path: str,
    interface: str,
    member: str,
    signature: str,
    body: list[Any],
) -> Message:
    return Message(
        message_type=MessageType.SIGNAL,
        sender=sender,
        path=path,
        interface=interface,
        member=member,
        signature=signature,
        body=body,
    )


def test_logind_watcher_verifies_sender_and_tracks_owner_changes() -> None:
    bus = _FakeBus()
    events: list[bool] = []
    watcher = LogindWatcher(bus, events.append)  # type: ignore[arg-type]
    asyncio.run(watcher.start())
    assert bus.calls[0].member == "GetNameOwner"
    match_rules = [msg.body[0] for msg in bus.calls if msg.member == "AddMatch"]
    assert any("PrepareForSleep" in rule for rule in match_rules)
    assert any("NameOwnerChanged" in rule for rule in match_rules)
    handler = bus.handlers[0]

    def sleep_signal(sender: str, starting: bool, path: str = "/org/freedesktop/login1") -> Message:
        return _signal(
            sender,
            path,
            "org.freedesktop.login1.Manager",
            "PrepareForSleep",
            "b",
            [starting],
        )

    handler(sleep_signal(":1.42", True))
    handler(sleep_signal(":1.42", False))
    # Spoofed sender or path must be ignored.
    handler(sleep_signal(":1.99", True))
    handler(sleep_signal(":1.42", True, path="/org/freedesktop/login1/fake"))
    assert events == [True, False]

    # After logind restarts, the new unique-name owner is accepted.
    owner_changed = _signal(
        "org.freedesktop.DBus",
        "/org/freedesktop/DBus",
        "org.freedesktop.DBus",
        "NameOwnerChanged",
        "sss",
        ["org.freedesktop.login1", ":1.42", ":1.55"],
    )
    handler(owner_changed)
    handler(sleep_signal(":1.55", False))
    assert events == [True, False, False]


def test_daemon_sighup_triggers_rescan_and_emits_signal(
    private_bus: str,
    reference_root: Path,
    daemon_factory: Any,
) -> None:
    proc = daemon_factory(reference_root)

    async def scenario() -> None:
        client = await DaemonClient.connect(private_bus)
        events: list[tuple[str, list[Any]]] = []
        await client.add_signal_handler(lambda member, args: events.append((member, args)))
        try:
            write_text(reference_root, "/sys/class/dmi/id/product_name", "SIGHUP Test\n")
            proc.send_signal(signal.SIGHUP)
            loop = asyncio.get_running_loop()
            deadline = loop.time() + 3.0
            while ("DeviceChanged", []) not in events and loop.time() < deadline:
                await asyncio.sleep(0.02)
            assert ("DeviceChanged", []) in events
            status = await client.get_status()
            assert status["device"]["product_name"] == "SIGHUP Test"
        finally:
            await client.close()

    asyncio.run(scenario())


def test_daemon_sigterm_exits_cleanly_and_releases_lock(
    private_bus: str,
    reference_root: Path,
    daemon_factory: Any,
) -> None:
    proc = daemon_factory(reference_root)
    proc.terminate()
    assert proc.wait(timeout=5) == 0
    with InstanceLock(HostSystem(root=reference_root)):
        pass


def test_second_daemon_instance_fails_with_lock_error(
    private_bus: str,
    reference_root: Path,
    daemon_factory: Any,
) -> None:
    import os
    import subprocess
    import sys

    daemon_factory(reference_root)
    env = os.environ.copy()
    env["MSI_CENTER_BUS_ADDRESS"] = private_bus
    env["MSI_CENTER_SYSFS_ROOT"] = str(reference_root)
    second = subprocess.Popen(
        [sys.executable, "-m", "msi_center.daemon"],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    _out, err = second.communicate(timeout=5)
    assert second.returncode == 1
    assert "already running" in err
