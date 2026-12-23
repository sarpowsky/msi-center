"""Shared GUI state for one daemon module.

A ``ModuleModel`` owns the controller callbacks of a module and marshals them onto the Qt
thread. Every view of the module binds to the same model, so the Dashboard and the module
page can never show different values.
"""

from __future__ import annotations

import copy
from collections.abc import Mapping
from concurrent.futures import Future
from dataclasses import dataclass
from typing import Any

from PyQt6.QtCore import QObject, pyqtSignal

from msi_center.clients.gui.labels import reason_text
from msi_center.core.errors import NotAuthorizedError


@dataclass(frozen=True)
class Feedback:
    """The outcome of the last user action; ``kind`` picks the notice style."""

    kind: str  # "success", "error", "denied" or "info"
    text: str


@dataclass(frozen=True)
class _Request:
    patch: dict[str, Any]
    save: bool
    success: str


def same_value(left: Any, right: Any) -> bool:
    return type(left) is type(right) and left == right


class ModuleModel(QObject):
    changed = pyqtSignal()  # type: ignore[call-arg]
    schema_changed = pyqtSignal()  # type: ignore[call-arg]
    feedback = pyqtSignal(object)  # type: ignore[call-arg]

    _apply_finished = pyqtSignal(object, object)  # type: ignore[call-arg]
    _apply_failed = pyqtSignal(object)  # type: ignore[call-arg]
    _refresh_finished = pyqtSignal(object)  # type: ignore[call-arg]
    _refresh_failed = pyqtSignal(str)  # type: ignore[call-arg]
    _external_state = pyqtSignal(object)  # type: ignore[call-arg]
    _external_schema = pyqtSignal(object)  # type: ignore[call-arg]
    _availability = pyqtSignal(bool, object)  # type: ignore[call-arg]

    def __init__(
        self,
        title: str,
        controller: Any,
        state: Mapping[str, Any] | None = None,
        schema: Mapping[str, Any] | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)  # type: ignore[arg-type]
        self.title = title
        self.state: dict[str, Any] = copy.deepcopy(dict(state or {}))
        self.available = True
        self.reason: str | None = None
        self.busy = False
        self.refreshing = False
        self._quiet = False
        self.apply_warnings: list[str] = []
        self._schema: dict[str, Any] = copy.deepcopy(dict(schema or {}))
        self._controller = controller
        self._active: _Request | None = None
        self._queued: _Request | None = None
        self._denied: _Request | None = None
        self._alive = True

        self.destroyed.connect(self._on_destroyed)
        self._apply_finished.connect(self._on_apply_finished)
        self._apply_failed.connect(self._on_apply_failed)
        self._refresh_finished.connect(self._on_refresh_finished)
        self._refresh_failed.connect(self._on_refresh_failed)
        self._external_state.connect(self._on_external_state)
        self._external_schema.connect(self._on_external_schema)
        self._availability.connect(self.set_available)

        for name, signal in (
            ("subscribe_state", self._external_state),
            ("subscribe_schema", self._external_schema),
            ("subscribe_availability", self._availability),
        ):
            subscribe = getattr(controller, name, None)
            if callable(subscribe):
                subscribe(lambda *args, target=signal: self._safe_emit(target, *args))

    # -- reading ---------------------------------------------------------------

    @property
    def settings(self) -> dict[str, Any]:
        settings = self.state.get("settings")
        return settings if isinstance(settings, dict) else {}

    @property
    def specs(self) -> list[dict[str, Any]]:
        raw = self._schema.get("settings")
        return [item for item in raw if isinstance(item, dict)] if isinstance(raw, list) else []

    def spec(self, key: str) -> dict[str, Any] | None:
        return next((item for item in self.specs if item.get("key") == key), None)

    def value(self, key: str) -> Any:
        """The value to display: what is being written, else what the daemon reported."""
        for request in (self._queued, self._active):
            if request is not None and key in request.patch:
                return request.patch[key]
        return self.settings.get(key)

    @property
    def warnings(self) -> list[str]:
        raw = self.state.get("warnings")
        result = [str(item) for item in raw if item] if isinstance(raw, list) else []
        return result + [item for item in self.apply_warnings if item not in result]

    @property
    def can_retry(self) -> bool:
        return self._denied is not None and self.available

    # -- writing ---------------------------------------------------------------

    def request(self, patch: Mapping[str, Any]) -> bool:
        """Write the values that differ from the current ones."""
        changes = {
            key: value
            for key, value in patch.items()
            if not same_value(self.value(key), value)
        }
        return self.submit(changes) if changes else False

    def submit(
        self, patch: Mapping[str, Any], save: bool = False, success: str = ""
    ) -> bool:
        """Write a patch as is. While a write is running the next one waits for it."""
        if not self.available:
            self.feedback.emit(Feedback("error", self.unavailable_text()))
            return False
        request = _Request(copy.deepcopy(dict(patch)), save, success)
        if self.busy:
            if self._queued is not None:
                request = _Request(
                    {**self._queued.patch, **request.patch},
                    save or self._queued.save,
                    success or self._queued.success,
                )
            self._queued = request
            self.changed.emit()
            return True
        self._start(request)
        return True

    def retry(self) -> None:
        request = self._denied
        if request is None or self.busy or not self.available:
            return
        self._denied = None
        self._start(request)

    def cancel_denied(self) -> None:
        self._denied = None
        self.feedback.emit(Feedback("info", "Cancelled. Nothing was changed."))
        self.changed.emit()

    def _start(self, request: _Request) -> None:
        self._active = request
        self._denied = None
        self.busy = True
        self.apply_warnings = []
        self.changed.emit()
        try:
            future = self._controller.apply(copy.deepcopy(request.patch), request.save)
        except Exception as exc:
            self._on_apply_failed(exc)
            return

        def done(result: Future[Any]) -> None:
            try:
                payload = result.result()
            except BaseException as exc:
                self._safe_emit(self._apply_failed, exc)
                return
            state, details = payload, None
            if isinstance(payload, dict) and isinstance(payload.get("state"), dict):
                state, details = payload["state"], payload.get("result")
            self._safe_emit(self._apply_finished, state, details)

        future.add_done_callback(done)

    def _on_apply_finished(self, state: object, details: object) -> None:
        request = self._active
        if isinstance(state, dict):
            self.state = copy.deepcopy(state)
        result = details if isinstance(details, dict) else {}
        warnings, errors = result.get("warnings"), result.get("errors")
        self.apply_warnings = [str(w) for w in warnings] if isinstance(warnings, list) else []
        if isinstance(errors, list) and errors:
            text = "The laptop did not accept the change. " + "; ".join(str(e) for e in errors)
            self.feedback.emit(Feedback("error", text))
        else:
            message = request.success if request is not None else ""
            self.feedback.emit(Feedback("success", message or "Applied and read back."))
        self._finish()

    def _on_apply_failed(self, error: object) -> None:
        if isinstance(error, NotAuthorizedError):
            self._denied = self._active
            self._queued = None
            self.feedback.emit(
                Feedback("denied", "Administrator permission was denied. Nothing was changed.")
            )
        else:
            self.feedback.emit(Feedback("error", f"Could not apply the change: {error}"))
        self._finish()
        if self._denied is None:
            # The write may have been partly done, so do not trust the old state.
            self.refresh(quiet=True)

    def _finish(self) -> None:
        self._active = None
        self.busy = False
        queued, self._queued = self._queued, None
        if queued is not None and self.available:
            self._start(queued)
        else:
            self.changed.emit()

    # -- state -----------------------------------------------------------------

    def refresh(self, *_clicked: object, quiet: bool = False) -> None:
        if self.refreshing or not self.available:
            return
        self._quiet = quiet
        self.refreshing = True
        self.changed.emit()
        try:
            future = self._controller.refresh()
        except Exception as exc:
            self._on_refresh_failed(str(exc))
            return

        def done(result: Future[Any]) -> None:
            try:
                state = result.result()
            except BaseException as exc:
                self._safe_emit(self._refresh_failed, str(exc))
                return
            self._safe_emit(self._refresh_finished, state)

        future.add_done_callback(done)

    def set_available(self, available: bool, reason: object = None) -> None:
        self.available = available
        self.reason = None if available or reason is None else str(reason)
        if not available:
            self._denied = None
            self._queued = None
        self.changed.emit()

    def unavailable_text(self) -> str:
        headline, _help = reason_text(self.reason)
        return f"{self.title} is not available: {headline}."

    def _on_refresh_finished(self, state: object) -> None:
        self.refreshing = False
        if isinstance(state, dict):
            self.state = copy.deepcopy(state)
        self.changed.emit()

    def _on_refresh_failed(self, message: str) -> None:
        self.refreshing = False
        if not self._quiet:
            self.feedback.emit(Feedback("error", f"Could not read {self.title}: {message}"))
        self.changed.emit()

    def _on_external_state(self, state: object) -> None:
        if isinstance(state, dict):
            self.state = copy.deepcopy(state)
            self.changed.emit()

    def _on_external_schema(self, schema: object) -> None:
        if isinstance(schema, dict):
            self._schema = copy.deepcopy(schema)
            self.schema_changed.emit()
            self.changed.emit()

    def _on_destroyed(self, *_args: object) -> None:
        self._alive = False

    def _safe_emit(self, signal: Any, *args: Any) -> None:
        # Futures can resolve on the bridge thread after the window is gone.
        if not self._alive:
            return
        try:
            signal.emit(*args)
        except (RuntimeError, AttributeError):
            pass
