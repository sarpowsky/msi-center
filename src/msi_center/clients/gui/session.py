"""Connects the window to the daemon, and reconnects when the daemon comes back."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from msi_center.clients.gui.bridge import (
    BridgeLightingController,
    BridgeModuleController,
    BridgeProfilesController,
    DaemonGuiBridge,
)
from msi_center.clients.gui.window import MainWindow

_CALL_TIMEOUT = 10.0
RETRY_MS = 5000


class Session(QObject):
    _loaded = pyqtSignal(object, object)  # type: ignore[call-arg]
    _failed = pyqtSignal(str)  # type: ignore[call-arg]
    _presence = pyqtSignal(object, bool)  # type: ignore[call-arg]

    def __init__(
        self,
        window: MainWindow,
        bus_address: str | None = None,
        bridge_factory: Callable[..., Any] = DaemonGuiBridge,
    ) -> None:
        super().__init__(window)  # type: ignore[arg-type]
        self._window = window
        self._bus_address = bus_address
        self._factory = bridge_factory
        self._bridge: Any | None = None
        self._thread: threading.Thread | None = None
        self._closed = False
        self._loaded.connect(self._on_loaded)
        self._failed.connect(self._on_failed)
        self._presence.connect(self._on_presence)
        self.retry_timer = QTimer(self)
        self.retry_timer.setSingleShot(True)
        self.retry_timer.setInterval(RETRY_MS)
        self.retry_timer.timeout.connect(self.connect_now)
        window.retry_requested.connect(self._retry)

    def _retry(self) -> None:
        self._window.show_connecting()
        self.connect_now()

    def connect_now(self) -> None:
        """Connect on a worker thread; a slow or missing daemon never blocks the window."""
        if self._closed or (self._thread is not None and self._thread.is_alive()):
            return
        self.retry_timer.stop()
        old, self._bridge = self._bridge, None
        self._thread = threading.Thread(target=self._connect, args=(old,), daemon=True)
        self._thread.start()

    def _connect(self, old: Any | None) -> None:
        if old is not None:
            old.close()
        bridge = self._factory(bus_address=self._bus_address)
        try:
            bridge.start()
            bridge.add_listener(
                lambda kind, payload: self._on_event(bridge, kind, payload)
            )
            payload = self._collect(bridge)
        except Exception as exc:
            bridge.close()
            self._emit(self._failed, str(exc) or type(exc).__name__)
            return
        if not self._emit(self._loaded, bridge, payload):
            bridge.close()

    def _emit(self, signal: Any, *args: Any) -> bool:
        if self._closed:
            return False
        try:
            signal.emit(*args)
        except RuntimeError:  # the window is already gone
            return False
        return True

    @staticmethod
    def _collect(bridge: Any) -> dict[str, Any]:
        modules = bridge.list_modules().result(timeout=_CALL_TIMEOUT)
        ids = [str(module.get("id")) for module in modules]
        return {
            "modules": modules,
            "states": {
                name: bridge.get_state(name).result(timeout=_CALL_TIMEOUT) for name in ids
            },
            "schemas": {
                name: bridge.get_schema(name).result(timeout=_CALL_TIMEOUT) for name in ids
            },
        }

    def _on_event(self, bridge: Any, kind: str, payload: Any) -> None:
        if kind == "daemon_presence":
            self._emit(self._presence, bridge, bool(payload))

    def _on_loaded(self, bridge: Any, payload: Any) -> None:
        self._bridge = bridge
        ids = list(payload["states"])
        self._window.load(
            payload["modules"],
            BridgeLightingController(bridge) if "lighting" in ids else None,
            payload["states"].get("lighting"),
            module_controllers={
                name: BridgeModuleController(bridge, name)
                for name in ids
                if name != "lighting"
            },
            module_states=payload["states"],
            module_schemas=payload["schemas"],
            profiles_controller=BridgeProfilesController(bridge),
        )

    def _on_failed(self, message: str) -> None:
        self._window.show_unavailable(message)
        self.retry_timer.start()

    def _on_presence(self, bridge: Any, present: bool) -> None:
        if bridge is not self._bridge:
            return
        if present:
            self.connect_now()
        else:
            self._window.show_unavailable("The service stopped while this window was open.")
            self.retry_timer.start()

    def close(self) -> None:
        self._closed = True
        self.retry_timer.stop()
        if self._thread is not None:
            self._thread.join(timeout=5.0)
        if self._bridge is not None:
            self._bridge.close()
            self._bridge = None
