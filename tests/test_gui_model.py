from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from msi_gui_preview import SCHEMAS, STATES, FakeModule
from PyQt6 import sip
from PyQt6.QtWidgets import QApplication

from msi_center.clients.gui.model import Feedback, ModuleModel
from msi_center.core.errors import NotAuthorizedError


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    app = QApplication.instance() or QApplication([])
    assert isinstance(app, QApplication)
    return app


def _wait(predicate: Callable[[], bool], timeout: float = 2.0) -> None:
    deadline = time.time() + timeout
    while not predicate() and time.time() < deadline:
        QApplication.processEvents()
        time.sleep(0.005)
    assert predicate()


def _model() -> tuple[ModuleModel, FakeModule, list[Feedback]]:
    fake = FakeModule(STATES["performance"])
    model = ModuleModel("Performance", fake, STATES["performance"], SCHEMAS["performance"])
    seen: list[Feedback] = []
    model.feedback.connect(seen.append)
    return model, fake, seen


def test_request_writes_only_real_changes(qapp: QApplication) -> None:
    model, fake, seen = _model()
    assert model.request({"shift_mode": "comfort"}) is False
    assert fake.calls == []
    assert model.request({"shift_mode": "turbo", "fan_mode": "auto"}) is True
    assert fake.calls == [({"shift_mode": "turbo"}, False)]
    assert model.value("shift_mode") == "turbo"
    assert seen[-1].kind == "success"
    # An integer 0/1 is not the same value as False/True.
    assert model.request({"cooler_boost": True}) is True


def test_changes_made_while_writing_are_merged_and_sent_next(qapp: QApplication) -> None:
    model, fake, _seen = _model()
    fake.deferred = []
    model.request({"shift_mode": "turbo"})
    assert model.busy and model.value("shift_mode") == "turbo"
    model.request({"fan_mode": "silent"})
    model.request({"shift_mode": "eco"})
    assert len(fake.calls) == 1
    first = {"settings": {**STATES["performance"]["settings"], "shift_mode": "turbo"}}
    worker = threading.Thread(target=fake.deferred[0].set_result, args=(first,))
    worker.start()
    worker.join(2)
    _wait(lambda: len(fake.calls) == 2)
    assert fake.calls[1] == ({"fan_mode": "silent", "shift_mode": "eco"}, False)


def test_failed_write_reports_and_falls_back_to_the_reported_value(qapp: QApplication) -> None:
    model, fake, seen = _model()
    fake.error = RuntimeError("sysfs write failed")
    model.request({"shift_mode": "turbo"})
    assert model.value("shift_mode") == "comfort"
    assert seen[-1].kind == "error" and "sysfs write failed" in seen[-1].text
    assert not model.busy


def test_state_is_read_again_after_a_failed_write(qapp: QApplication) -> None:
    # A lighting write that breaks half way leaves the daemon's state unknown.
    fake = FakeModule({"known": True, "settings": {"effect": "wave"}}, plain=True)
    model = ModuleModel("Lighting", fake, fake.state)
    seen: list[Feedback] = []
    model.feedback.connect(seen.append)
    fake.error = RuntimeError("hid write failed")
    fake.state = {"known": False, "settings": None}
    model.submit({"effect": "off"})
    assert fake.refresh_calls == 1
    assert model.state["known"] is False
    assert [item.kind for item in seen] == ["error"]


def test_read_back_mismatch_is_an_error_not_a_success(qapp: QApplication) -> None:
    model, fake, seen = _model()
    fake.result_errors = ["cooler_boost: read-back mismatch: requested on, actual off"]
    model.request({"cooler_boost": True})
    assert [item.kind for item in seen] == ["error"]
    assert "read-back mismatch" in seen[0].text
    assert model.value("cooler_boost") is False


def test_denied_write_can_be_retried_or_cancelled(qapp: QApplication) -> None:
    model, fake, seen = _model()
    fake.error = NotAuthorizedError("polkit action denied")
    model.request({"shift_mode": "turbo"})
    assert seen[-1].kind == "denied"
    assert model.value("shift_mode") == "comfort" and model.can_retry
    fake.error = None
    model.retry()
    assert fake.calls[0] == fake.calls[1]
    assert seen[-1].kind == "success"
    assert not model.can_retry

    fake.error = NotAuthorizedError("polkit action denied")
    model.request({"shift_mode": "eco"})
    model.cancel_denied()
    model.retry()
    assert len(fake.calls) == 3


def test_unavailable_module_never_writes_and_drops_a_denied_request(
    qapp: QApplication,
) -> None:
    model, fake, seen = _model()
    fake.error = NotAuthorizedError("polkit action denied")
    model.request({"shift_mode": "turbo"})
    fake.availability_callbacks[0](False, "msi_ec_not_loaded")
    assert not model.available and model.reason == "msi_ec_not_loaded"
    model.retry()
    model.request({"shift_mode": "eco"})
    assert len(fake.calls) == 1
    assert "not available" in seen[-1].text
    fake.availability_callbacks[0](True, None)
    assert model.available and model.reason is None and not model.can_retry


def test_result_warnings_join_state_warnings_without_duplicates(qapp: QApplication) -> None:
    fake = FakeModule({"settings": {"a": 1}, "warnings": ["tlp detected"]})
    model = ModuleModel("Battery", fake, fake.state)
    model.apply_warnings = ["tlp detected", "Super Battery overrides"]
    assert model.warnings == ["tlp detected", "Super Battery overrides"]


def test_late_result_after_the_model_is_deleted_is_ignored(qapp: QApplication) -> None:
    model, fake, _seen = _model()
    fake.deferred = []
    model.request({"shift_mode": "turbo"})
    sip.delete(model)
    worker = threading.Thread(
        target=fake.deferred[0].set_exception, args=(RuntimeError("late"),)
    )
    worker.start()
    worker.join(2)
    qapp.processEvents()


def test_external_state_and_schema_replace_the_shown_values(qapp: QApplication) -> None:
    model, fake, _seen = _model()
    schemas: list[int] = []
    model.schema_changed.connect(lambda: schemas.append(len(model.specs)))
    fake.state_callbacks[0]({"settings": {"shift_mode": "eco"}})
    assert model.value("shift_mode") == "eco"
    fake.schema_callbacks[0]({"settings": [{"key": "shift_mode", "kind": "enum"}]})
    assert schemas == [1]


def test_refresh_reads_state_and_reports_failure(qapp: QApplication) -> None:
    model, fake, seen = _model()
    fake.state["settings"] = {"shift_mode": "turbo"}
    model.refresh()
    assert model.value("shift_mode") == "turbo" and not model.refreshing

    def broken() -> object:
        raise RuntimeError("daemon unavailable")

    fake.refresh = broken  # type: ignore[assignment,method-assign]
    model.refresh()
    assert "daemon unavailable" in seen[-1].text and not model.refreshing
