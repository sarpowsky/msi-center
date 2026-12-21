"""Event sources: udev monitor (pyudev) and logind PrepareForSleep."""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Callable, Mapping
from typing import Any, Protocol

from dbus_fast import Message, MessageType

from msi_center.core.errors import BackendError

_WATCHED_SUBSYSTEMS = frozenset({"hidraw", "power_supply", "leds", "platform", "usb"})


class MonitorLike(Protocol):
    def poll(self, timeout: float | None = None) -> Any: ...


def _default_monitor() -> MonitorLike:
    import pyudev  # type: ignore[import-untyped]  # lazy import for hardware-free tests

    context = pyudev.Context()
    monitor = pyudev.Monitor.from_netlink(context)
    for subsystem in sorted(_WATCHED_SUBSYSTEMS):
        monitor.filter_by(subsystem=subsystem)
    return monitor  # type: ignore[no-any-return]


class UdevWatcher:
    def __init__(
        self,
        callback: Callable[[], None],
        monitor_factory: Callable[[], MonitorLike] | None = None,
        poll_timeout: float = 0.5,
    ) -> None:
        self._callback = callback
        self._monitor_factory = monitor_factory or _default_monitor
        self._poll_timeout = poll_timeout
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._logger = logging.getLogger("msi_center.daemon.events")

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run,
            name="msi-center-udev",
            daemon=True,
        )
        self._thread.start()

    def _run(self) -> None:
        try:
            monitor = self._monitor_factory()
        except Exception as exc:
            self._logger.warning("udev monitor unavailable: %s", exc)
            return
        while not self._stop.is_set():
            try:
                event = monitor.poll(self._poll_timeout)
            except Exception as exc:
                self._logger.warning("udev monitor error: %s", exc)
                return
            if event is None:
                continue
            subsystem = getattr(event, "subsystem", None)
            if subsystem is not None and subsystem not in _WATCHED_SUBSYSTEMS:
                continue
            try:
                self._callback()
            except Exception:
                self._logger.exception("udev callback failed")

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=self._poll_timeout * 4 + 1.0)
            self._thread = None


class LogindWatcher:
    """Subscribe to logind PrepareForSleep signals on an existing bus connection."""

    _LOGIN1_NAME = "org.freedesktop.login1"
    _LOGIN1_PATH = "/org/freedesktop/login1"
    _LOGIN1_INTERFACE = "org.freedesktop.login1.Manager"

    def __init__(self, bus: Any, callback: Callable[[bool], None]) -> None:
        self._bus = bus
        self._callback = callback
        self._owner: str | None = None
        self._logger = logging.getLogger("msi_center.daemon.events")

    async def _bus_call(self, msg: Message) -> Any:
        try:
            reply = await asyncio.wait_for(self._bus.call(msg), timeout=5.0)
        except Exception as exc:
            raise BackendError(f"logind D-Bus call failed: {exc}") from exc
        if reply.message_type == MessageType.ERROR:
            raise BackendError(f"logind is not available on the bus ({reply.error_name})")
        return reply

    def _dbus_message(
        self,
        member: str,
        signature: str = "",
        body: list[Any] | None = None,
    ) -> Message:
        return Message(
            destination="org.freedesktop.DBus",
            path="/org/freedesktop/DBus",
            interface="org.freedesktop.DBus",
            member=member,
            signature=signature,
            body=list(body or []),
        )

    async def _add_match(self, rule: str) -> None:
        await self._bus_call(self._dbus_message("AddMatch", "s", [rule]))

    async def start(self) -> None:
        owner_reply = await self._bus_call(
            self._dbus_message("GetNameOwner", "s", [self._LOGIN1_NAME])
        )
        if not owner_reply.body:
            raise BackendError("logind is not available on the bus")
        self._owner = str(owner_reply.body[0])
        await self._add_match(
            f"type='signal',sender='{self._LOGIN1_NAME}',"
            f"interface='{self._LOGIN1_INTERFACE}',member='PrepareForSleep',"
            f"path='{self._LOGIN1_PATH}'"
        )
        await self._add_match(
            "type='signal',sender='org.freedesktop.DBus',"
            "interface='org.freedesktop.DBus',member='NameOwnerChanged',"
            "path='/org/freedesktop/DBus',"
            f"arg0='{self._LOGIN1_NAME}'"
        )
        self._bus.add_message_handler(self._on_message)

    def _on_message(self, msg: Message) -> bool:
        if msg.message_type != MessageType.SIGNAL:
            return False
        if (
            msg.sender == "org.freedesktop.DBus"
            and msg.interface == "org.freedesktop.DBus"
            and msg.member == "NameOwnerChanged"
        ):
            body = list(msg.body or [])
            if len(body) >= 3 and body[0] == self._LOGIN1_NAME:
                self._owner = str(body[2]) if body[2] else None
            return False
        if (
            msg.interface != self._LOGIN1_INTERFACE
            or msg.member != "PrepareForSleep"
            or msg.path != self._LOGIN1_PATH
        ):
            return False
        if self._owner is None or msg.sender != self._owner:
            return False
        starting = bool(msg.body[0]) if msg.body else False
        try:
            self._callback(starting)
        except Exception:
            self._logger.exception("logind callback failed")
        return False


def _variant_value(value: Any) -> Any:
    return value.value if hasattr(value, "value") else value


class PowerProfilesWatcher:
    """Watch power-profiles-daemon's ActiveProfile property on the system bus."""

    _NAME = "net.hadess.PowerProfiles"
    _PATH = "/net/hadess/PowerProfiles"
    _IFACE = "net.hadess.PowerProfiles"

    def __init__(self, bus: Any, callback: Callable[[str | None], None]) -> None:
        self._bus = bus
        self._callback = callback
        self._owner: str | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        self._logger = logging.getLogger("msi_center.daemon.events")

    async def _bus_call(self, msg: Message) -> Any:
        try:
            reply = await asyncio.wait_for(self._bus.call(msg), timeout=5.0)
        except Exception as exc:
            raise BackendError(f"PPD D-Bus call failed: {exc}") from exc
        if reply.message_type == MessageType.ERROR:
            raise BackendError(
                f"power-profiles-daemon is not available on the bus ({reply.error_name})"
            )
        return reply

    def _dbus_message(
        self,
        member: str,
        signature: str = "",
        body: list[Any] | None = None,
    ) -> Message:
        return Message(
            destination="org.freedesktop.DBus",
            path="/org/freedesktop/DBus",
            interface="org.freedesktop.DBus",
            member=member,
            signature=signature,
            body=list(body or []),
        )

    async def _add_match(self, rule: str) -> None:
        await self._bus_call(self._dbus_message("AddMatch", "s", [rule]))

    def _safe_callback(self, profile: str | None) -> None:
        try:
            self._callback(profile)
        except Exception:
            self._logger.exception("PPD callback failed")

    async def _query_active_profile(self) -> str | None:
        try:
            reply = await self._bus_call(
                Message(
                    destination=self._NAME,
                    path=self._PATH,
                    interface="org.freedesktop.DBus.Properties",
                    member="Get",
                    signature="ss",
                    body=[self._IFACE, "ActiveProfile"],
                )
            )
        except BackendError:
            return None
        if not reply.body:
            return None
        value = _variant_value(reply.body[0])
        return value if isinstance(value, str) else None

    async def _refresh_from_new_owner(self) -> None:
        self._safe_callback(await self._query_active_profile())

    def _schedule_refresh(self) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        task: asyncio.Task[None] = loop.create_task(self._refresh_from_new_owner())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def start(self) -> str | None:
        # Always subscribe first so PPD can appear after the daemon starts.
        await self._add_match(
            f"type='signal',sender='{self._NAME}',"
            "interface='org.freedesktop.DBus.Properties',member='PropertiesChanged',"
            f"path='{self._PATH}',arg0='{self._IFACE}'"
        )
        await self._add_match(
            "type='signal',sender='org.freedesktop.DBus',"
            "interface='org.freedesktop.DBus',member='NameOwnerChanged',"
            "path='/org/freedesktop/DBus',"
            f"arg0='{self._NAME}'"
        )
        self._bus.add_message_handler(self._on_message)
        try:
            owner_reply = await self._bus_call(
                self._dbus_message("GetNameOwner", "s", [self._NAME])
            )
        except BackendError:
            self._owner = None
            return None
        if not owner_reply.body:
            self._owner = None
            return None
        self._owner = str(owner_reply.body[0])
        return await self._query_active_profile()

    def _on_message(self, msg: Message) -> bool:
        if msg.message_type != MessageType.SIGNAL:
            return False
        if (
            msg.sender == "org.freedesktop.DBus"
            and msg.interface == "org.freedesktop.DBus"
            and msg.member == "NameOwnerChanged"
        ):
            body = list(msg.body or [])
            if len(body) >= 3 and body[0] == self._NAME:
                new_owner = str(body[2]) if body[2] else None
                self._owner = new_owner
                if new_owner is None:
                    self._safe_callback(None)
                else:
                    self._schedule_refresh()
            return False
        if (
            msg.interface != "org.freedesktop.DBus.Properties"
            or msg.member != "PropertiesChanged"
            or msg.path != self._PATH
        ):
            return False
        if self._owner is None or msg.sender != self._owner:
            return False
        body = list(msg.body or [])
        if len(body) < 2 or body[0] != self._IFACE:
            return False
        changed = body[1]
        if not isinstance(changed, Mapping) or "ActiveProfile" not in changed:
            return False
        value = _variant_value(changed["ActiveProfile"])
        if not isinstance(value, str):
            return False
        self._safe_callback(value)
        return False
