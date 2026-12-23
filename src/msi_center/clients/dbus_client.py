"""Async D-Bus client for msi-centered (raw Message RPC over JSON)."""

from __future__ import annotations

import asyncio
import json
import logging
import os
from collections.abc import Callable, Mapping
from typing import Any, cast

from dbus_fast import Message, MessageType
from dbus_fast.aio import MessageBus
from dbus_fast.constants import BusType

from msi_center.core.errors import (
    BackendError,
    ConfigError,
    DaemonTimeoutError,
    DaemonUnavailableError,
    MsiCenterError,
    NotAuthorizedError,
    ProfileError,
    UnavailableError,
    ValidationError,
)
from msi_center.daemon.constants import (
    BUS_NAME,
    INTERFACE,
    OBJECT_PATH,
    unavailable_message,
)

SignalCallback = Callable[[str, list[Any]], None]

_ERROR_CLASSES: dict[str, type[MsiCenterError]] = {
    "org.msicenter.Error.NotAuthorized": NotAuthorizedError,
    "org.msicenter.Error.Validation": ValidationError,
    "org.msicenter.Error.Unavailable": UnavailableError,
    "org.msicenter.Error.Profile": ProfileError,
    "org.msicenter.Error.Config": ConfigError,
    "org.msicenter.Error.Backend": BackendError,
    "org.freedesktop.DBus.Error.AccessDenied": NotAuthorizedError,
}
_DAEMON_UNAVAILABLE_ERRORS = {
    "org.freedesktop.DBus.Error.ServiceUnknown",
    "org.freedesktop.DBus.Error.NameHasNoOwner",
    "org.freedesktop.DBus.Error.NoReply",
    "org.freedesktop.DBus.Error.Disconnected",
}
_SIGNAL_NAMES = {
    "ModuleStateChanged",
    "DeviceChanged",
    "ActiveProfileChanged",
    "AutoSwitchTriggered",
}


def _map_error(error_name: str, text: str) -> MsiCenterError:
    return _ERROR_CLASSES.get(error_name, BackendError)(text)


class DaemonClient:
    def __init__(self, bus: MessageBus, mutation_timeout: float = 150.0) -> None:
        self._bus = bus
        self._mutation_timeout = mutation_timeout
        self._signal_handlers: list[SignalCallback] = []
        self._owner_handlers: list[Callable[[bool], None]] = []
        self._message_handler_added = False
        self._daemon_owner: str | None = None
        self._logger = logging.getLogger("msi_center.client")

    @classmethod
    async def connect(
        cls,
        bus_address: str | None = None,
        timeout: float = 5.0,
    ) -> DaemonClient:
        if bus_address is None:
            bus_address = os.environ.get("MSI_CENTER_BUS_ADDRESS", "").strip() or None
        try:
            if bus_address:
                bus = await asyncio.wait_for(
                    MessageBus(bus_address=bus_address).connect(),
                    timeout=timeout,
                )
            else:
                bus = await asyncio.wait_for(
                    MessageBus(bus_type=BusType.SYSTEM).connect(),
                    timeout=timeout,
                )
        except Exception as exc:
            raise DaemonUnavailableError(unavailable_message(exc)) from exc
        return cls(bus)

    @property
    def unique_name(self) -> str:
        return str(self._bus.unique_name or "")

    async def close(self) -> None:
        try:
            if self._message_handler_added:
                self._bus.remove_message_handler(self._on_message)
                self._message_handler_added = False
            self._bus.disconnect()
        except Exception:
            pass

    async def _call(
        self,
        method: str,
        signature: str = "",
        body: list[Any] | None = None,
        timeout: float = 10.0,
    ) -> Any:
        msg = Message(
            destination=BUS_NAME,
            path=OBJECT_PATH,
            interface=INTERFACE,
            member=method,
            signature=signature,
            body=list(body or []),
        )
        try:
            reply = await asyncio.wait_for(self._bus.call(msg), timeout=timeout)
        except TimeoutError as exc:
            raise DaemonTimeoutError(
                f"msi-centered daemon did not respond within {timeout:.0f}s"
            ) from exc
        except Exception as exc:
            raise DaemonUnavailableError(unavailable_message(exc)) from exc
        if reply.message_type == MessageType.ERROR:
            error_name = reply.error_name or ""
            text = str(reply.body[0]) if reply.body else error_name
            if error_name in _DAEMON_UNAVAILABLE_ERRORS:
                raise DaemonUnavailableError(unavailable_message(text))
            raise _map_error(error_name, text)
        if reply.message_type != MessageType.METHOD_RETURN or not reply.body:
            raise BackendError("invalid response from daemon")
        try:
            return json.loads(reply.body[0])
        except (TypeError, json.JSONDecodeError) as exc:
            raise BackendError(f"invalid JSON response from daemon: {exc}") from exc

    # ------------------------------------------------------------------
    # Read-only API
    # ------------------------------------------------------------------
    async def get_info(self) -> dict[str, Any]:
        return cast(dict[str, Any], await self._call("GetInfo"))

    async def get_status(self) -> dict[str, Any]:
        return cast(dict[str, Any], await self._call("GetStatus"))

    async def list_modules(self) -> list[dict[str, Any]]:
        return cast(list[dict[str, Any]], await self._call("ListModules"))

    async def get_schema(self, module_name: str) -> dict[str, Any]:
        return cast(dict[str, Any], await self._call("GetSchema", "s", [module_name]))

    async def get_state(self, module_name: str) -> dict[str, Any]:
        return cast(dict[str, Any], await self._call("GetState", "s", [module_name]))

    async def get_all_states(self) -> dict[str, Any]:
        return cast(dict[str, Any], await self._call("GetAllStates"))

    async def doctor(self, include_dump: bool = False) -> dict[str, Any]:
        return cast(dict[str, Any], await self._call("Doctor", "b", [include_dump]))

    async def rescan(self) -> dict[str, Any]:
        return cast(dict[str, Any], await self._call("Rescan"))

    # ------------------------------------------------------------------
    # Writes
    # ------------------------------------------------------------------
    async def apply(
        self,
        module_name: str,
        patch: Mapping[str, Any],
        options: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        patch_json = json.dumps(patch, ensure_ascii=False, sort_keys=True)
        options_json = json.dumps(dict(options or {}), ensure_ascii=False, sort_keys=True)
        return cast(
            dict[str, Any],
            await self._call(
                "Apply",
                "sss",
                [module_name, patch_json, options_json],
                timeout=self._mutation_timeout,
            ),
        )

    async def list_profiles(self) -> list[dict[str, Any]]:
        return cast(list[dict[str, Any]], await self._call("ListProfiles"))

    async def get_profile(self, name: str) -> dict[str, Any]:
        return cast(dict[str, Any], await self._call("GetProfile", "s", [name]))

    async def save_profile(self, name: str, data: Mapping[str, Any]) -> dict[str, Any]:
        data_json = json.dumps(data, ensure_ascii=False, sort_keys=True)
        return cast(
            dict[str, Any],
            await self._call(
                "SaveProfile", "ss", [name, data_json], timeout=self._mutation_timeout
            ),
        )

    async def import_profile(self, name: str, toml_text: str) -> dict[str, Any]:
        return cast(
            dict[str, Any],
            await self._call(
                "ImportProfile",
                "ss",
                [name, toml_text],
                timeout=self._mutation_timeout,
            ),
        )

    async def export_profile(self, name: str) -> dict[str, Any]:
        return cast(dict[str, Any], await self._call("ExportProfile", "s", [name]))

    async def delete_profile(self, name: str) -> dict[str, Any]:
        return cast(
            dict[str, Any],
            await self._call(
                "DeleteProfile", "s", [name], timeout=self._mutation_timeout
            ),
        )

    async def apply_profile(
        self,
        name: str,
        options: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        options_json = json.dumps(dict(options or {}), ensure_ascii=False, sort_keys=True)
        return cast(
            dict[str, Any],
            await self._call(
                "ApplyProfile",
                "ss",
                [name, options_json],
                timeout=self._mutation_timeout,
            ),
        )

    async def set_auto_switch(self, config: Mapping[str, Any]) -> dict[str, Any]:
        config_json = json.dumps(dict(config), ensure_ascii=False, sort_keys=True)
        return cast(
            dict[str, Any],
            await self._call(
                "SetAutoSwitch",
                "s",
                [config_json],
                timeout=self._mutation_timeout,
            ),
        )

    async def get_auto_switch(self) -> dict[str, Any]:
        return cast(dict[str, Any], await self._call("GetAutoSwitch"))

    async def set_boot_restore(self, config: Mapping[str, Any]) -> dict[str, Any]:
        config_json = json.dumps(dict(config), ensure_ascii=False, sort_keys=True)
        return cast(
            dict[str, Any],
            await self._call(
                "SetBootRestore",
                "s",
                [config_json],
                timeout=self._mutation_timeout,
            ),
        )

    async def get_boot_restore(self) -> dict[str, Any]:
        return cast(dict[str, Any], await self._call("GetBootRestore"))

    async def clear_boot_restore(self) -> dict[str, Any]:
        return cast(
            dict[str, Any],
            await self._call(
                "ClearBootRestore", timeout=self._mutation_timeout
            ),
        )

    async def get_restore_status(self) -> dict[str, Any]:
        return cast(dict[str, Any], await self._call("GetRestoreStatus"))

    # ------------------------------------------------------------------
    # Signals
    # ------------------------------------------------------------------
    async def _dbus_call(
        self,
        member: str,
        signature: str = "",
        body: list[Any] | None = None,
        timeout: float = 5.0,
    ) -> Message:
        msg = Message(
            destination="org.freedesktop.DBus",
            path="/org/freedesktop/DBus",
            interface="org.freedesktop.DBus",
            member=member,
            signature=signature,
            body=list(body or []),
        )
        try:
            return await asyncio.wait_for(self._bus.call(msg), timeout=timeout)
        except Exception as exc:
            raise DaemonUnavailableError(unavailable_message(exc)) from exc

    async def add_signal_handler(self, callback: SignalCallback) -> None:
        if not self._message_handler_added:
            rule = (
                f"type='signal',sender='{BUS_NAME}',interface='{INTERFACE}',"
                f"path='{OBJECT_PATH}'"
            )
            reply = await self._dbus_call("AddMatch", "s", [rule])
            if reply.message_type == MessageType.ERROR:
                text = str(reply.body[0]) if reply.body else "AddMatch failed"
                raise BackendError(text)
            owner_reply = await self._dbus_call("GetNameOwner", "s", [BUS_NAME])
            if owner_reply.message_type == MessageType.METHOD_RETURN and owner_reply.body:
                self._daemon_owner = str(owner_reply.body[0])
            owner_rule = (
                "type='signal',sender='org.freedesktop.DBus',"
                "interface='org.freedesktop.DBus',member='NameOwnerChanged',"
                f"path='/org/freedesktop/DBus',arg0='{BUS_NAME}'"
            )
            owner_sub = await self._dbus_call("AddMatch", "s", [owner_rule])
            if owner_sub.message_type == MessageType.ERROR:
                text = str(owner_sub.body[0]) if owner_sub.body else "AddMatch failed"
                raise BackendError(text)
            self._bus.add_message_handler(self._on_message)
            self._message_handler_added = True
        self._signal_handlers.append(callback)

    def add_owner_handler(self, callback: Callable[[bool], None]) -> None:
        """Report the daemon leaving (``False``) or taking (``True``) its bus name.

        Needs the match rules that ``add_signal_handler`` installs.
        """
        self._owner_handlers.append(callback)

    def _on_message(self, msg: Message) -> bool:
        if msg.message_type != MessageType.SIGNAL:
            return False
        if (
            msg.interface == "org.freedesktop.DBus"
            and msg.member == "NameOwnerChanged"
            and msg.sender == "org.freedesktop.DBus"
        ):
            body = list(msg.body or [])
            if len(body) >= 3 and body[0] == BUS_NAME:
                self._daemon_owner = str(body[2]) if body[2] else None
                for handler in list(self._owner_handlers):
                    try:
                        handler(self._daemon_owner is not None)
                    except Exception:
                        self._logger.exception("owner handler failed")
            return False
        if msg.interface != INTERFACE or msg.path != OBJECT_PATH:
            return False
        member = msg.member or ""
        if member not in _SIGNAL_NAMES:
            return False
        if self._daemon_owner is None or msg.sender != self._daemon_owner:
            return False
        args = list(msg.body or [])
        for callback in list(self._signal_handlers):
            try:
                callback(member, args)
            except Exception:
                self._logger.exception("signal handler failed for %s", member)
        return False
