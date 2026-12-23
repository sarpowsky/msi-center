"""Background asyncio thread bridge between the Qt GUI and DaemonClient."""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from collections.abc import Callable, Coroutine, Mapping
from concurrent.futures import Future
from typing import Any, TypeVar

from msi_center.clients.dbus_client import DaemonClient

T = TypeVar("T")
BridgeListener = Callable[[str, Any], None]
StateCallback = Callable[[dict[str, Any]], None]
AvailabilityCallback = Callable[[bool, str | None], None]


class DaemonGuiBridge:
    def __init__(self, bus_address: str | None = None) -> None:
        self._bus_address = bus_address
        self._loop = asyncio.new_event_loop()
        self._client: DaemonClient | None = None
        self._ready = threading.Event()
        self._error: BaseException | None = None
        self._thread = threading.Thread(
            target=self._run,
            name="msi-center-gui-bus",
            daemon=True,
        )
        self._pending: set[Future[Any]] = set()
        self._pending_lock = threading.Lock()
        self._listeners: list[BridgeListener] = []
        self._listeners_lock = threading.Lock()
        self._logger = logging.getLogger("msi_center.gui.bridge")

    def start(self) -> None:
        self._thread.start()
        if not self._ready.wait(timeout=10.0):
            raise RuntimeError("timed out connecting to msi-centered daemon")
        if self._error is not None:
            raise RuntimeError(
                f"cannot connect to msi-centered daemon: {self._error}"
            ) from self._error

    def _run(self) -> None:
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._connect())
        except BaseException as exc:
            self._error = exc
            self._ready.set()
            return
        self._ready.set()
        self._loop.run_forever()

    async def _connect(self) -> None:
        self._client = await DaemonClient.connect(self._bus_address)
        await self._client.add_signal_handler(self._on_signal)
        self._client.add_owner_handler(
            lambda present: self._emit_listeners("daemon_presence", present)
        )

    def add_listener(self, listener: BridgeListener) -> None:
        with self._listeners_lock:
            self._listeners.append(listener)

    def _emit_listeners(self, kind: str, payload: Any) -> None:
        with self._listeners_lock:
            listeners = list(self._listeners)
        for listener in listeners:
            try:
                listener(kind, payload)
            except Exception:
                self._logger.exception("bridge listener failed for %s", kind)

    def _on_signal(self, member: str, args: list[Any]) -> None:
        kind = member
        payload: Any = None
        if member == "ModuleStateChanged" and len(args) >= 2:
            module_name = str(args[0])
            raw_state = args[1]
            try:
                state = json.loads(raw_state) if isinstance(raw_state, str) else None
            except (TypeError, json.JSONDecodeError):
                state = None
            if module_name == "lighting":
                kind = "lighting_state"
                payload = state
            else:
                kind = "module_state"
                payload = {"module": module_name, "state": state}
        elif member == "DeviceChanged":
            kind = "device_changed"
        elif member == "ActiveProfileChanged":
            kind = "active_profile_changed"
            payload = args[0] if args else None
        elif member == "AutoSwitchTriggered":
            kind = "auto_switch_triggered"
            payload = list(args)
        self._emit_listeners(kind, payload)

    def submit(
        self,
        factory: Callable[[DaemonClient], Coroutine[Any, Any, T]],
    ) -> Future[T]:
        if self._client is None or not self._loop.is_running():
            raise RuntimeError("daemon bridge is not connected")
        future: Future[T] = asyncio.run_coroutine_threadsafe(
            factory(self._client), self._loop
        )
        with self._pending_lock:
            self._pending.add(future)

        def _done(done_future: Future[Any]) -> None:
            with self._pending_lock:
                self._pending.discard(done_future)

        future.add_done_callback(_done)
        return future

    def list_modules(self) -> Future[list[dict[str, Any]]]:
        return self.submit(lambda client: client.list_modules())

    def get_state(self, module: str) -> Future[dict[str, Any]]:
        return self.submit(lambda client: client.get_state(module))

    def get_schema(self, module: str) -> Future[dict[str, Any]]:
        return self.submit(lambda client: client.get_schema(module))

    def apply(
        self,
        module: str,
        patch: Mapping[str, Any],
        save: bool,
    ) -> Future[dict[str, Any]]:
        return self.submit(lambda client: self._apply_state_only(client, module, patch, save))

    def apply_with_result(
        self,
        module: str,
        patch: Mapping[str, Any],
        save: bool,
    ) -> Future[dict[str, Any]]:
        return self.submit(
            lambda client: self._apply_result_and_state(client, module, patch, save)
        )

    async def _apply_state_only(
        self,
        client: DaemonClient,
        module: str,
        patch: Mapping[str, Any],
        save: bool,
    ) -> dict[str, Any]:
        combined = await self._apply_result_and_state(client, module, patch, save)
        state = combined["state"]
        return state if isinstance(state, dict) else {}

    async def _apply_result_and_state(
        self,
        client: DaemonClient,
        module: str,
        patch: Mapping[str, Any],
        save: bool,
    ) -> dict[str, Any]:
        result = await client.apply(module, patch, {"save": save})
        state = await client.get_state(module)
        return {"result": result, "state": state}

    def list_profiles(self) -> Future[list[dict[str, Any]]]:
        return self.submit(lambda client: client.list_profiles())

    def get_profile(self, name: str) -> Future[dict[str, Any]]:
        return self.submit(lambda client: client.get_profile(name))

    def save_profile(self, name: str, data: Mapping[str, Any]) -> Future[dict[str, Any]]:
        return self.submit(lambda client: client.save_profile(name, data))

    def apply_profile(
        self, name: str, save: bool = False
    ) -> Future[dict[str, Any]]:
        return self.submit(
            lambda client: client.apply_profile(name, {"save": save})
        )

    def delete_profile(self, name: str) -> Future[dict[str, Any]]:
        return self.submit(lambda client: client.delete_profile(name))

    def export_profile(self, name: str) -> Future[dict[str, Any]]:
        return self.submit(lambda client: client.export_profile(name))

    def import_profile(self, name: str, toml_text: str) -> Future[dict[str, Any]]:
        return self.submit(lambda client: client.import_profile(name, toml_text))

    def get_auto_switch(self) -> Future[dict[str, Any]]:
        return self.submit(lambda client: client.get_auto_switch())

    def set_auto_switch(self, config: Mapping[str, Any]) -> Future[dict[str, Any]]:
        return self.submit(lambda client: client.set_auto_switch(config))

    def get_boot_restore(self) -> Future[dict[str, Any]]:
        return self.submit(lambda client: client.get_boot_restore())

    def set_boot_restore(self, config: Mapping[str, Any]) -> Future[dict[str, Any]]:
        return self.submit(lambda client: client.set_boot_restore(config))

    def clear_boot_restore(self) -> Future[dict[str, Any]]:
        return self.submit(lambda client: client.clear_boot_restore())

    def get_restore_status(self) -> Future[dict[str, Any]]:
        return self.submit(lambda client: client.get_restore_status())

    async def _shutdown(self) -> None:
        current = asyncio.current_task()
        tasks = [task for task in asyncio.all_tasks() if task is not current]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        if self._client is not None:
            try:
                await self._client.close()
            except Exception:
                pass

    def close(self) -> None:
        if self._thread.is_alive():
            if self._loop.is_running():
                with self._pending_lock:
                    pending = list(self._pending)
                for future in pending:
                    future.cancel()
                try:
                    asyncio.run_coroutine_threadsafe(
                        self._shutdown(), self._loop
                    ).result(timeout=5.0)
                except Exception:
                    pass
                self._loop.call_soon_threadsafe(self._loop.stop)
            self._thread.join(timeout=5.0)
        self._client = None
        if not self._loop.is_closed():
            self._loop.close()


class BridgeModuleController:
    def __init__(self, bridge: DaemonGuiBridge, module_name: str) -> None:
        self._bridge = bridge
        self._module_name = module_name
        self._state_callbacks: list[StateCallback] = []
        self._availability_callbacks: list[AvailabilityCallback] = []
        self._schema_callbacks: list[StateCallback] = []
        self._last_schema: dict[str, Any] | None = None
        self._callbacks_lock = threading.Lock()
        bridge.add_listener(self._on_bridge_event)

    def apply(
        self, patch: Mapping[str, Any], save: bool = False
    ) -> Future[dict[str, Any]]:
        return self._bridge.apply_with_result(self._module_name, patch, save)

    def refresh(self) -> Future[dict[str, Any]]:
        return self._bridge.get_state(self._module_name)

    def subscribe_state(self, callback: StateCallback) -> None:
        with self._callbacks_lock:
            self._state_callbacks.append(callback)

    def subscribe_availability(self, callback: AvailabilityCallback) -> None:
        with self._callbacks_lock:
            self._availability_callbacks.append(callback)

    def subscribe_schema(self, callback: StateCallback) -> None:
        with self._callbacks_lock:
            self._schema_callbacks.append(callback)

    def _on_bridge_event(self, kind: str, payload: Any) -> None:
        expected_kind = (
            "lighting_state" if self._module_name == "lighting" else "module_state"
        )
        if kind == expected_kind:
            if self._module_name == "lighting":
                if isinstance(payload, dict):
                    self._emit_state(payload)
            elif (
                isinstance(payload, dict)
                and payload.get("module") == self._module_name
                and isinstance(payload.get("state"), dict)
            ):
                self._emit_state(payload["state"])
        elif kind == "device_changed":
            self._refresh_from_daemon()

    def _emit_state(self, state: dict[str, Any]) -> None:
        with self._callbacks_lock:
            callbacks = list(self._state_callbacks)
        for callback in callbacks:
            try:
                callback(state)
            except Exception:
                pass

    def _emit_availability(self, available: bool, reason: str | None) -> None:
        with self._callbacks_lock:
            callbacks = list(self._availability_callbacks)
        for callback in callbacks:
            try:
                callback(available, reason)
            except Exception:
                pass

    def _emit_schema(self, schema: dict[str, Any]) -> None:
        with self._callbacks_lock:
            if schema == self._last_schema:
                return
            self._last_schema = schema
            callbacks = list(self._schema_callbacks)
        for callback in callbacks:
            try:
                callback(schema)
            except Exception:
                pass

    def _refresh_from_daemon(self) -> None:
        try:
            state_future = self._bridge.get_state(self._module_name)
            modules_future = self._bridge.list_modules()
            schema_future = self._bridge.get_schema(self._module_name)
        except Exception:
            return

        def on_state(future: Future[dict[str, Any]]) -> None:
            try:
                state = future.result()
            except Exception:
                return
            if isinstance(state, dict):
                self._emit_state(state)

        def on_schema(future: Future[dict[str, Any]]) -> None:
            try:
                schema = future.result()
            except Exception:
                return
            if isinstance(schema, dict):
                self._emit_schema(schema)

        def on_modules(future: Future[list[dict[str, Any]]]) -> None:
            try:
                modules = future.result()
            except Exception:
                return
            for module in modules:
                if (
                    isinstance(module, dict)
                    and module.get("id") == self._module_name
                ):
                    available = module.get("status") != "unavailable"
                    reason = module.get("reason")
                    self._emit_availability(
                        available,
                        None if available else (str(reason) if reason is not None else None),
                    )
                    return

        state_future.add_done_callback(on_state)
        schema_future.add_done_callback(on_schema)
        modules_future.add_done_callback(on_modules)


class BridgeLightingController(BridgeModuleController):
    def __init__(self, bridge: DaemonGuiBridge) -> None:
        super().__init__(bridge, "lighting")

    def apply(
        self, patch: Mapping[str, Any], save: bool = False
    ) -> Future[dict[str, Any]]:
        # LightingPage expects the plain state dict from apply.
        return self._bridge.apply("lighting", patch, save)


class BridgeProfilesController:
    """Bridge controller for the Profiles & Automation page."""

    def __init__(self, bridge: DaemonGuiBridge) -> None:
        self._bridge = bridge
        self._refresh_callbacks: list[Callable[[], None]] = []
        self._callbacks_lock = threading.Lock()
        bridge.add_listener(self._on_bridge_event)

    def subscribe_refresh(self, callback: Callable[[], None]) -> None:
        with self._callbacks_lock:
            self._refresh_callbacks.append(callback)

    def _on_bridge_event(self, kind: str, payload: Any) -> None:
        if kind not in {
            "active_profile_changed",
            "auto_switch_triggered",
            "device_changed",
        }:
            return
        with self._callbacks_lock:
            callbacks = list(self._refresh_callbacks)
        for callback in callbacks:
            try:
                callback()
            except Exception:
                pass

    def list_profiles(self) -> Future[list[dict[str, Any]]]:
        return self._bridge.list_profiles()

    def get_profile(self, name: str) -> Future[dict[str, Any]]:
        return self._bridge.get_profile(name)

    def save_profile(self, name: str, data: Mapping[str, Any]) -> Future[dict[str, Any]]:
        return self._bridge.save_profile(name, data)

    def apply_profile(self, name: str, save: bool = False) -> Future[dict[str, Any]]:
        return self._bridge.apply_profile(name, save)

    def delete_profile(self, name: str) -> Future[dict[str, Any]]:
        return self._bridge.delete_profile(name)

    def export_profile(self, name: str) -> Future[dict[str, Any]]:
        return self._bridge.export_profile(name)

    def import_profile(self, name: str, toml_text: str) -> Future[dict[str, Any]]:
        return self._bridge.import_profile(name, toml_text)

    def get_auto_switch(self) -> Future[dict[str, Any]]:
        return self._bridge.get_auto_switch()

    def set_auto_switch(self, config: Mapping[str, Any]) -> Future[dict[str, Any]]:
        return self._bridge.set_auto_switch(config)

    def get_boot_restore(self) -> Future[dict[str, Any]]:
        return self._bridge.get_boot_restore()

    def set_boot_restore(self, config: Mapping[str, Any]) -> Future[dict[str, Any]]:
        return self._bridge.set_boot_restore(config)

    def clear_boot_restore(self) -> Future[dict[str, Any]]:
        return self._bridge.clear_boot_restore()

    def get_restore_status(self) -> Future[dict[str, Any]]:
        return self._bridge.get_restore_status()
