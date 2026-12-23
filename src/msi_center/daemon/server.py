"""D-Bus service transport for DaemonService (raw Message RPC over JSON)."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Coroutine
from typing import Any

from dbus_fast import Message, MessageType
from dbus_fast.aio import MessageBus
from dbus_fast.constants import BusType, RequestNameReply

from msi_center.core.errors import (
    BackendError,
    ConfigError,
    MsiCenterError,
    NotAuthorizedError,
    ProfileError,
    UnavailableError,
    ValidationError,
)
from msi_center.core.service import DaemonService
from msi_center.daemon.constants import BUS_NAME, INTERFACE, OBJECT_PATH

MAX_JSON_BYTES = 64 * 1024
MAX_JSON_DEPTH = 32

_ERROR_NAMES: dict[type[MsiCenterError], str] = {
    NotAuthorizedError: "org.msicenter.Error.NotAuthorized",
    ValidationError: "org.msicenter.Error.Validation",
    UnavailableError: "org.msicenter.Error.Unavailable",
    ProfileError: "org.msicenter.Error.Profile",
    ConfigError: "org.msicenter.Error.Config",
    BackendError: "org.msicenter.Error.Backend",
}

_METHOD_SIGNATURES: dict[str, str] = {
    "GetInfo": "",
    "GetStatus": "",
    "ListModules": "",
    "GetSchema": "s",
    "GetState": "s",
    "GetAllStates": "",
    "Apply": "sss",
    "ListProfiles": "",
    "GetProfile": "s",
    "SaveProfile": "ss",
    "ImportProfile": "ss",
    "ExportProfile": "s",
    "DeleteProfile": "s",
    "ApplyProfile": "ss",
    "SetAutoSwitch": "s",
    "GetAutoSwitch": "",
    "SetBootRestore": "s",
    "GetBootRestore": "",
    "ClearBootRestore": "",
    "GetRestoreStatus": "",
    "Doctor": "b",
    "Rescan": "",
}

_SIGNAL_SIGNATURES: dict[str, str] = {
    "ModuleStateChanged": "ss",
    "DeviceChanged": "",
    "ActiveProfileChanged": "s",
    "AutoSwitchTriggered": "ss",
}


def _reject_json_constant(value: str) -> Any:
    raise ValueError(f"non-finite JSON constant: {value}")


def _check_json_depth(value: Any, label: str) -> None:
    """Reject deep nesting explicitly; Python 3.14's JSON parser no longer does."""
    pending: list[tuple[Any, int]] = [(value, 1)]
    while pending:
        item, depth = pending.pop()
        if not isinstance(item, (dict, list)):
            continue
        if depth > MAX_JSON_DEPTH:
            raise ValidationError(f"{label} JSON nesting exceeds {MAX_JSON_DEPTH} levels")
        children = item.values() if isinstance(item, dict) else item
        pending.extend((child, depth + 1) for child in children)


def _decode_json(text: Any, label: str) -> Any:
    if not isinstance(text, str):
        raise ValidationError(f"{label} must be JSON text")
    if len(text.encode("utf-8", errors="replace")) > MAX_JSON_BYTES:
        raise ValidationError(f"{label} JSON exceeds {MAX_JSON_BYTES} bytes")
    try:
        value = json.loads(text, parse_constant=_reject_json_constant)
    except (json.JSONDecodeError, ValueError, RecursionError) as exc:
        raise ValidationError(f"invalid JSON for {label}: {exc}") from exc
    _check_json_depth(value, label)
    return value


def _error_name_for(exc: MsiCenterError) -> str:
    for exc_type, name in _ERROR_NAMES.items():
        if isinstance(exc, exc_type):
            return name
    return "org.msicenter.Error.Backend"


class DaemonBusServer:
    def __init__(
        self,
        service: DaemonService,
        bus_address: str | None = None,
        bus: MessageBus | None = None,
        rescan_coordinator: Any | None = None,
    ) -> None:
        self._service = service
        self._bus_address = bus_address
        self._bus: MessageBus | None = bus
        self._loop: asyncio.AbstractEventLoop | None = None
        self._rescan_coordinator = rescan_coordinator
        self._tasks: set[asyncio.Task[None]] = set()
        self._logger = logging.getLogger("msi_center.daemon.bus")

    async def start(self) -> None:
        if self._bus is None:
            if self._bus_address:
                self._bus = await MessageBus(bus_address=self._bus_address).connect()
            else:
                self._bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
        bus = self._bus
        # Register the message handler before owning the name so no early call is missed.
        self._bus.add_message_handler(self._on_message)
        reply = await bus.request_name(BUS_NAME)
        if reply != RequestNameReply.PRIMARY_OWNER:
            self._bus.remove_message_handler(self._on_message)
            bus.disconnect()
            raise BackendError(f"could not acquire D-Bus name {BUS_NAME}: {reply.name}")
        self._loop = asyncio.get_running_loop()
        self._service.set_signal_sink(self._emit_signal)

    async def stop(self) -> None:
        self._service.set_signal_sink(None)
        for task in list(self._tasks):
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()
        if self._bus is not None:
            try:
                self._bus.disconnect()
            except Exception:
                pass
            self._bus = None
        self._loop = None

    def _spawn(self, coro: Coroutine[Any, Any, None]) -> None:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _on_message(self, msg: Message) -> bool:
        if msg.message_type != MessageType.METHOD_CALL:
            return False
        if msg.interface != INTERFACE or msg.path != OBJECT_PATH:
            return False
        self._spawn(self._handle_call(msg))
        return True

    async def _handle_call(self, msg: Message) -> None:
        member = msg.member or ""
        try:
            if member not in _METHOD_SIGNATURES:
                await self._send_error(
                    msg,
                    "org.freedesktop.DBus.Error.UnknownMethod",
                    f"unknown method: {member}",
                )
                return
            expected = _METHOD_SIGNATURES[member]
            if (msg.signature or "") != expected:
                await self._send_error(
                    msg,
                    "org.msicenter.Error.Validation",
                    f"invalid signature for {member}: expected {expected!r}, "
                    f"got {msg.signature!r}",
                )
                return
            args = list(msg.body or [])
            result = await self._dispatch(member, args, msg.sender or "")
            payload = json.dumps(result, ensure_ascii=False, sort_keys=True, allow_nan=False)
            await self._bus_send(Message.new_method_return(msg, "s", [payload]))
        except MsiCenterError as exc:
            await self._send_error(msg, _error_name_for(exc), str(exc))
        except Exception:
            self._logger.exception("unhandled error while handling %s", member)
            await self._send_error(
                msg,
                "org.msicenter.Error.Backend",
                "internal daemon error",
            )

    async def _dispatch(self, member: str, args: list[Any], sender: str) -> Any:
        service = self._service
        if member == "GetInfo":
            return service.get_info()
        if member == "GetStatus":
            return service.get_status()
        if member == "ListModules":
            return service.list_modules()
        if member == "GetSchema":
            return service.get_schema(args[0])
        if member == "GetState":
            return service.get_state(args[0])
        if member == "GetAllStates":
            return service.get_all_states()
        if member == "Apply":
            patch = _decode_json(args[1], "patch")
            options = _decode_json(args[2], "options")
            return await service.apply(args[0], patch, options, sender)
        if member == "ListProfiles":
            return service.list_profiles()
        if member == "GetProfile":
            return service.get_profile(args[0])
        if member == "SaveProfile":
            data = _decode_json(args[1], "profile")
            return await service.save_profile(args[0], data, sender)
        if member == "ImportProfile":
            return await service.import_profile(args[0], args[1], sender)
        if member == "ExportProfile":
            return service.export_profile(args[0])
        if member == "DeleteProfile":
            return await service.delete_profile(args[0], sender)
        if member == "ApplyProfile":
            options = _decode_json(args[1], "options")
            return await service.apply_profile(args[0], options, sender)
        if member == "SetAutoSwitch":
            config = _decode_json(args[0], "automation config")
            return await service.set_auto_switch(config, sender)
        if member == "GetAutoSwitch":
            return service.get_auto_switch()
        if member == "SetBootRestore":
            config = _decode_json(args[0], "boot restore config")
            return await service.set_boot_restore(config, sender)
        if member == "GetBootRestore":
            return service.get_boot_restore()
        if member == "ClearBootRestore":
            return await service.clear_boot_restore(sender)
        if member == "GetRestoreStatus":
            return service.get_restore_status()
        if member == "Doctor":
            return service.doctor(include_dump=bool(args[0]))
        if member == "Rescan":
            if self._rescan_coordinator is not None:
                return await self._rescan_coordinator.request()
            return await asyncio.to_thread(service.rescan)
        raise ValidationError(f"unknown method: {member}")

    async def _bus_send(self, msg: Message) -> None:
        if self._bus is not None:
            await self._bus.send(msg)

    async def _send_error(self, msg: Message, error_name: str, text: str) -> None:
        try:
            await self._bus_send(Message.new_error(msg, error_name, text))
        except Exception:
            self._logger.exception("failed to send D-Bus error reply")

    def _emit_signal(self, name: str, args: tuple[Any, ...]) -> None:
        if self._bus is None or name not in _SIGNAL_SIGNATURES:
            return
        signature = _SIGNAL_SIGNATURES[name]
        body = list(args) if signature else []
        signal_msg = Message.new_signal(OBJECT_PATH, INTERFACE, name, signature, body)
        loop = self._loop
        if loop is None:
            return
        # Signals may be emitted from worker threads (e.g. to_thread rescan).
        loop.call_soon_threadsafe(self._dispatch_signal, signal_msg)

    def _dispatch_signal(self, msg: Message) -> None:
        self._spawn(self._send_signal(msg))

    async def _send_signal(self, msg: Message) -> None:
        try:
            await self._bus_send(msg)
        except Exception:
            self._logger.exception("failed to send D-Bus signal %s", msg.member)
