"""Polkit authorization through org.freedesktop.PolicyKit1."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from dbus_fast import Message, MessageType, Variant

from msi_center.daemon.constants import (
    POLKIT_BUS_NAME,
    POLKIT_INTERFACE,
    POLKIT_OBJECT_PATH,
)


class PolkitAuthorizer:
    def __init__(
        self,
        bus: Any,
        bus_name: str = POLKIT_BUS_NAME,
        timeout: float = 120.0,
    ) -> None:
        self._bus = bus
        self._bus_name = bus_name
        self._timeout = timeout

    def _build_message(self, action: str, sender: str, cancellation_id: str) -> Message:
        subject = ["system-bus-name", {"name": Variant("s", sender)}]
        return Message(
            destination=self._bus_name,
            path=POLKIT_OBJECT_PATH,
            interface=POLKIT_INTERFACE,
            member="CheckAuthorization",
            signature="(sa{sv})sa{ss}us",
            body=[subject, action, {}, 1, cancellation_id],
        )

    async def _cancel(self, cancellation_id: str) -> None:
        msg = Message(
            destination=self._bus_name,
            path=POLKIT_OBJECT_PATH,
            interface=POLKIT_INTERFACE,
            member="CancelCheckAuthorization",
            signature="s",
            body=[cancellation_id],
        )
        try:
            await asyncio.wait_for(self._bus.call(msg), timeout=1.0)
        except Exception:
            pass

    async def check(self, action: str, sender: str) -> bool:
        if not isinstance(sender, str) or not sender.startswith(":") or len(sender) < 2:
            return False
        cancellation_id = uuid.uuid4().hex
        msg = self._build_message(action, sender, cancellation_id)
        try:
            reply = await asyncio.wait_for(
                self._bus.call(msg),
                timeout=self._timeout,
            )
        except TimeoutError:
            await self._cancel(cancellation_id)
            return False
        except asyncio.CancelledError:
            await self._cancel(cancellation_id)
            raise
        except Exception:
            return False
        if reply.message_type != MessageType.METHOD_RETURN:
            return False
        try:
            body = reply.body[0]
            if not isinstance(body, (list, tuple)) or not body:
                return False
            authorized = body[0]
            return authorized if isinstance(authorized, bool) else False
        except (IndexError, TypeError):
            return False
