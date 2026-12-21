from __future__ import annotations

import os
import threading
import time
from concurrent.futures import Future
from pathlib import Path
from typing import Any

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6 import sip
from PyQt6.QtWidgets import QApplication

from msi_center.clients.gui.bridge import BridgeProfilesController, DaemonGuiBridge
from msi_center.clients.gui.profiles_page import ProfilesPage
from msi_center.clients.gui.window import MainWindow
from msi_center.modules.performance import PerformanceModule


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _wait_until(predicate: Any, timeout: float = 2.0) -> None:
    deadline = time.time() + timeout
    app = QApplication.instance()
    while not predicate() and time.time() < deadline:
        if app is not None:
            app.processEvents()
        time.sleep(0.01)
    assert predicate()


def _completed(value: Any) -> Future[Any]:
    future: Future[Any] = Future()
    future.set_result(value)
    return future


def _failed(error: Exception) -> Future[Any]:
    future: Future[Any] = Future()
    future.set_exception(error)
    return future


class FakeProfilesController:
    def __init__(self) -> None:
        self.profiles: list[dict[str, Any]] = [
            {
                "name": "balanced",
                "builtin": True,
                "schema_version": 1,
                "modules": {},
            },
            {
                "name": "gaming",
                "builtin": False,
                "schema_version": 1,
                "active": True,
                "modules": {"performance": {"shift_mode": "turbo"}},
            },
        ]
        self.auto: dict[str, Any] = {"on_ac": "balanced"}
        self.boot: dict[str, Any] = {
            "profile": "gaming",
            "modules": {"battery": {"charge_limit": 70}},
        }
        self.restore: dict[str, Any] = {
            "state": "idle",
            "profile": None,
            "pending": [],
            "warnings": [],
            "errors": [],
            "attempts": 0,
        }
        self.list_calls = 0
        self.applied: list[tuple[str, bool]] = []
        self.deleted: list[str] = []
        self.auto_calls: list[dict[str, Any]] = []
        self.boot_calls: list[dict[str, Any]] = []
        self.clear_boot_calls = 0
        self.import_calls: list[tuple[str, str]] = []
        self.refresh_callbacks: list[Any] = []
        self.deferred_futures: list[Future[Any]] = []
        self.apply_error: Exception | None = None
        self.apply_result: dict[str, Any] | None = None
        self.fail_list = False

    def list_profiles(self) -> Future[Any]:
        self.list_calls += 1
        if self.fail_list:
            return _failed(RuntimeError("daemon unavailable"))
        return _completed(list(self.profiles))

    def apply_profile(self, name: str, save: bool = False) -> Future[Any]:
        self.applied.append((name, save))
        future: Future[Any] = Future()
        self.deferred_futures.append(future)
        return future

    def delete_profile(self, name: str) -> Future[Any]:
        self.deleted.append(name)
        self.profiles = [item for item in self.profiles if item["name"] != name]
        return _completed({"deleted": name})

    def export_profile(self, name: str) -> Future[Any]:
        profile = next(item for item in self.profiles if item["name"] == name)
        modules_toml = ""
        for module, settings in profile.get("modules", {}).items():
            modules_toml += f"\n[modules.{module}]\n"
            for key, value in settings.items():
                modules_toml += f"{key} = {value!r}\n"
        return _completed(
            {
                "name": name,
                "schema_version": 1,
                "toml": f"schema_version = 1\n{modules_toml}",
            }
        )

    def import_profile(self, name: str, toml_text: str) -> Future[Any]:
        self.import_calls.append((name, toml_text))
        self.profiles.append(
            {
                "name": name,
                "builtin": False,
                "schema_version": 1,
                "modules": {},
            }
        )
        return _completed(
            {"name": name, "builtin": False, "schema_version": 1, "modules": {}}
        )

    def get_auto_switch(self) -> Future[Any]:
        return _completed(dict(self.auto))

    def set_auto_switch(self, config: dict[str, Any]) -> Future[Any]:
        self.auto_calls.append(dict(config))
        self.auto = dict(config)
        return _completed(dict(config))

    def get_boot_restore(self) -> Future[Any]:
        return _completed(dict(self.boot))

    def set_boot_restore(self, config: dict[str, Any]) -> Future[Any]:
        self.boot_calls.append(dict(config))
        self.boot = dict(config)
        return _completed(dict(config))

    def clear_boot_restore(self) -> Future[Any]:
        self.clear_boot_calls += 1
        self.boot = {"profile": None, "modules": {}}
        return _completed(dict(self.boot))

    def get_restore_status(self) -> Future[Any]:
        return _completed(dict(self.restore))

    def subscribe_refresh(self, callback: Any) -> None:
        self.refresh_callbacks.append(callback)


def test_profiles_page_lists_applies_deletes_and_saves_automation(
    qapp: QApplication, tmp_path: Path
) -> None:
    controller = FakeProfilesController()
    page = ProfilesPage(controller)
    _wait_until(lambda: page.profile_list.count() == 2)

    page.profile_list.setCurrentRow(1)
    qapp.processEvents()
    assert "gaming (active)" in page.profile_list.item(1).text()
    detail = page.profile_detail_label.text()
    assert "gaming" in detail
    assert "custom" in detail
    assert "Active: yes" in detail
    assert "performance" in detail

    controller.apply_result = {
        "profile": "gaming",
        "results": {"performance": {"applied": {"shift_mode": "turbo"}}},
        "warnings": ["example warning"],
        "errors": [],
    }
    page.apply_btn.click()
    assert controller.applied == [("gaming", False)]
    controller.deferred_futures[0].set_result(controller.apply_result)
    _wait_until(lambda: "Applied profile" in page.status_label.text())
    assert "example warning" in page.status_label.text()

    page.ac_combo.setCurrentText("balanced")
    page.battery_combo.setCurrentText("gaming")
    page.ppd_power_saver_combo.setCurrentText("balanced")
    page.save_auto_btn.click()
    _wait_until(lambda: bool(controller.auto_calls))
    assert controller.auto_calls[-1] == {
        "on_ac": "balanced",
        "on_battery": "gaming",
        "on_ppd_profile": {"power-saver": "balanced"},
    }

    page.restore_profile_combo.setCurrentText("gaming")
    page.save_boot_btn.click()
    _wait_until(lambda: bool(controller.boot_calls))
    assert controller.boot_calls[-1] == {
        "profile": "gaming",
        "modules": {"battery": {"charge_limit": 70}},
    }

    page.clear_boot_btn.click()
    _wait_until(lambda: controller.clear_boot_calls == 1)
    _wait_until(lambda: "cleared" in page.status_label.text().lower())

    exported = tmp_path / "exported.toml"
    page._export_profile_to("gaming", str(exported))
    _wait_until(lambda: exported.is_file())
    assert "schema_version = 1" in exported.read_text(encoding="utf-8")

    page.profile_list.setCurrentRow(1)
    qapp.processEvents()
    page.delete_btn.click()
    _wait_until(lambda: controller.deleted == ["gaming"])
    _wait_until(lambda: page.profile_list.count() == 1)


def test_profiles_page_errors_deferred_busy_deleted_and_external_refresh(
    qapp: QApplication,
) -> None:
    controller = FakeProfilesController()
    page = ProfilesPage(controller)
    _wait_until(lambda: page.profile_list.count() == 2)
    page.profile_list.setCurrentRow(1)
    qapp.processEvents()

    page.apply_btn.click()
    assert not page.apply_btn.isEnabled()
    page.apply_btn.click()
    assert len(controller.applied) == 1
    before_busy_refresh = controller.list_calls
    controller.refresh_callbacks[0]()
    time.sleep(0.02)
    assert controller.list_calls == before_busy_refresh
    controller.deferred_futures[0].set_result(
        {"profile": "gaming", "results": {}, "warnings": [], "errors": ["lighting: failed"]}
    )
    _wait_until(
        lambda: "Error" in page.status_label.text()
        and controller.list_calls > before_busy_refresh
    )
    assert "lighting: failed" in page.status_label.text()

    page.apply_btn.click()
    controller.deferred_futures[1].set_exception(RuntimeError("daemon exploded"))
    _wait_until(lambda: "daemon exploded" in page.status_label.text())
    assert page.apply_btn.isEnabled()

    before_lists = controller.list_calls
    assert controller.refresh_callbacks
    controller.refresh_callbacks[0]()
    _wait_until(lambda: controller.list_calls > before_lists)

    failing = FakeProfilesController()
    failing.fail_list = True
    page2 = ProfilesPage(failing)
    _wait_until(lambda: "daemon unavailable" in page2.status_label.text())

    page._import_profile_text("big", "x" * (70 * 1024))
    qapp.processEvents()
    assert "too large" in page.status_label.text().lower()
    assert controller.import_calls == []

    deleted_controller = FakeProfilesController()
    doomed = ProfilesPage(deleted_controller)
    _wait_until(lambda: doomed.profile_list.count() == 2)
    doomed.profile_list.setCurrentRow(1)
    qapp.processEvents()
    doomed.apply_btn.click()
    sip.delete(doomed)
    worker = threading.Thread(
        target=deleted_controller.deferred_futures[0].set_result,
        args=({"profile": "gaming", "results": {}, "warnings": [], "errors": []},),
    )
    worker.start()
    worker.join(timeout=2)
    qapp.processEvents()


def test_bridge_profiles_controller_roundtrip(
    private_bus: str,
    healthy_root: Path,
    daemon_thread_factory,
) -> None:
    daemon_thread_factory(healthy_root, modules=[PerformanceModule()])
    bridge = DaemonGuiBridge(bus_address=private_bus)
    bridge.start()
    try:
        controller = BridgeProfilesController(bridge)
        refresh_events: list[int] = []
        controller.subscribe_refresh(lambda: refresh_events.append(1))
        profiles = controller.list_profiles().result(timeout=5)
        assert [item["name"][:7] for item in profiles[:3]] == [
            "balance",
            "quiet",
            "max",
        ]
        saved = controller.save_profile(
            "gaming", {"modules": {"performance": {"shift_mode": "turbo"}}}
        ).result(timeout=5)
        assert saved["schema_version"] == 1
        applied = controller.apply_profile("gaming", False).result(timeout=5)
        assert applied["results"]["performance"]["applied"] == {"shift_mode": "turbo"}
        exported = controller.export_profile("gaming").result(timeout=5)
        imported = controller.import_profile("copy", exported["toml"]).result(timeout=5)
        assert imported["name"] == "copy"
        rules = controller.set_auto_switch(
            {
                "on_ac": "gaming",
                "on_battery": "balanced",
                "on_ppd_profile": {"balanced": "gaming"},
            }
        ).result(timeout=5)
        assert rules["on_ppd_profile"] == {"balanced": "gaming"}
        assert controller.get_auto_switch().result(timeout=5) == rules
        restore = controller.set_boot_restore(
            {"profile": "balanced", "modules": {}}
        ).result(timeout=5)
        assert restore["profile"] == "balanced"
        assert controller.get_boot_restore().result(timeout=5) == restore
        cleared = controller.clear_boot_restore().result(timeout=5)
        assert cleared["profile"] is None
        assert controller.get_boot_restore().result(timeout=5) == cleared
        status = controller.get_restore_status().result(timeout=5)
        assert status["state"] in {"idle", "applied", "degraded"}
        assert controller.delete_profile("copy").result(timeout=5) == {"deleted": "copy"}

        # Signal-driven refresh callback is wired for automation/profile changes.
        controller._on_bridge_event("active_profile_changed", "gaming")
        assert refresh_events
    finally:
        bridge.close()


def test_main_window_includes_profiles_page_when_controller_supplied(
    qapp: QApplication,
) -> None:
    controller = FakeProfilesController()
    window = MainWindow([], profiles_controller=controller)
    assert window.module_list.count() == 1
    assert window.module_list.item(0).text() == "Profiles & Automation"
    page = window.stack.widget(0)
    assert isinstance(page, ProfilesPage)
