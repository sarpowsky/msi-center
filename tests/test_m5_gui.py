from __future__ import annotations

import os
import threading
import time
from concurrent.futures import Future
from pathlib import Path
from typing import Any

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from msi_gui_preview import build_window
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
        self.saved: list[tuple[str, dict[str, Any]]] = []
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

    def save_profile(self, name: str, data: dict[str, Any]) -> Future[Any]:
        self.saved.append((name, dict(data)))
        self.profiles.append({"name": name, "builtin": False, "modules": data["modules"]})
        return _completed({"name": name})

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


def _page(controller: FakeProfilesController, **kwargs: Any) -> ProfilesPage:
    page = ProfilesPage(controller, **kwargs)
    _wait_until(lambda: page.profile_list.count() == len(controller.profiles))
    return page


def _choose(combo: Any, name: str | None) -> None:
    combo.setCurrentIndex(combo.findData(name))


def test_profiles_page_lists_and_applies(qapp: QApplication) -> None:
    controller = FakeProfilesController()
    page = _page(controller)
    assert "gaming (active)" in page.profile_list.item(1).text()
    assert page.profile_name_label.text() == "gaming"  # the active one is preselected
    assert "Performance mode: Turbo" in page.profile_detail_label.text()
    assert not page.delete_btn.isHidden()
    page.apply_btn.click()
    assert controller.applied == [("gaming", False)]
    assert not page.apply_btn.isEnabled()
    page.apply_btn.click()
    assert len(controller.applied) == 1
    controller.deferred_futures[0].set_result(
        {
            "results": {"performance": {"applied": {"shift_mode": "turbo"}}},
            "warnings": ["example warning"],
            "errors": [],
        }
    )
    _wait_until(lambda: "Applied gaming" in page.notice.text)
    assert "example warning" in page.notice.text
    page.profile_list.setCurrentRow(0)
    assert "changes nothing" in page.profile_detail_label.text()
    assert page.delete_btn.isHidden()


def test_profile_apply_outcomes_are_told_apart(qapp: QApplication) -> None:
    controller = FakeProfilesController()
    page = _page(controller)
    outcomes: list[tuple[Any, str, str]] = [
        ({"results": {}, "errors": ["lighting: failed"]}, "error", "Could not apply"),
        (
            {"results": {"performance": {}}, "errors": ["lighting: failed"]},
            "error",
            "only part",
        ),
        ({"results": {}, "warnings": [], "errors": []}, "info", "changed nothing"),
    ]
    for index, (result, kind, text) in enumerate(outcomes):
        page.apply_btn.click()
        controller.deferred_futures[index].set_result(result)
        assert page.notice.kind == kind and text in page.notice.text
    page.apply_btn.click()
    controller.deferred_futures[-1].set_exception(RuntimeError("daemon exploded"))
    assert "daemon exploded" in page.notice.text
    assert page.apply_btn.isEnabled()


def test_automation_and_restore_are_saved_explicitly(qapp: QApplication) -> None:
    controller = FakeProfilesController()
    page = _page(controller)
    assert not page.save_auto_btn.isEnabled() and not page.save_boot_btn.isEnabled()
    _choose(page.battery_combo, "gaming")
    _choose(page.ppd_power_saver_combo, "balanced")
    assert controller.auto_calls == []
    # An outside change must not throw the unsaved choice away.
    controller.refresh_callbacks[0]()
    assert page.battery_combo.currentData() == "gaming"
    page.save_auto_btn.click()
    assert controller.auto_calls == [
        {
            "on_ac": "balanced",
            "on_battery": "gaming",
            "on_ppd_profile": {"power-saver": "balanced"},
        }
    ]
    assert not page.save_auto_btn.isEnabled()

    _choose(page.restore_profile_combo, "balanced")
    page.save_boot_btn.click()
    assert controller.boot_calls == [
        {"profile": "balanced", "modules": {"battery": {"charge_limit": 70}}}
    ]
    page.clear_boot_btn.click()
    assert controller.clear_boot_calls == 1
    assert page.restore_profile_combo.currentData() is None


def test_missing_profile_in_a_rule_is_kept_visible(qapp: QApplication) -> None:
    controller = FakeProfilesController()
    controller.auto = {"on_ac": "gone"}
    page = _page(controller)
    assert page.ac_combo.currentText() == "gone (missing)"
    assert not page.save_auto_btn.isEnabled()


def test_delete_can_be_undone(qapp: QApplication) -> None:
    controller = FakeProfilesController()
    page = _page(controller)
    page.delete_btn.click()
    assert controller.deleted == ["gaming"]
    assert page.profile_list.count() == 1
    undo = page.notice.action("Undo")
    assert undo is not None
    undo.click()
    assert controller.saved == [
        (
            "gaming",
            {"schema_version": 1, "modules": {"performance": {"shift_mode": "turbo"}}},
        )
    ]


def test_current_settings_become_a_profile(qapp: QApplication) -> None:
    controller = FakeProfilesController()
    settings = {"performance": {"shift_mode": "eco"}}
    page = _page(controller, current_settings=lambda: settings)
    page._save_current("  Büro / Ofis ")
    assert controller.saved == [("b-ro-ofis", {"schema_version": 1, "modules": settings})]
    page._save_current("gaming")
    assert "already exists" in page.notice.text
    page._save_current("???")
    assert "letters or digits" in page.notice.text
    settings.clear()
    page._save_current("empty")
    assert "no known settings" in page.notice.text
    assert len(controller.saved) == 1


def test_export_import_and_size_limit(qapp: QApplication, tmp_path: Path) -> None:
    controller = FakeProfilesController()
    page = _page(controller)
    target = tmp_path / "exported.toml"
    page._export_profile_to("gaming", str(target))
    assert "schema_version = 1" in target.read_text(encoding="utf-8")
    page._export_profile_to("gaming", str(tmp_path / "missing" / "x.toml"))
    assert "Could not write" in page.notice.text
    page._import_profile_text("big", "x" * (70 * 1024))
    assert "too large" in page.notice.text and controller.import_calls == []
    page._import_profile_text("small", "schema_version = 1\n")
    assert controller.import_calls == [("small", "schema_version = 1\n")]
    assert page.profile_list.count() == 3


def test_profiles_load_failure_busy_refresh_and_deletion(qapp: QApplication) -> None:
    failing = FakeProfilesController()
    failing.fail_list = True
    page = ProfilesPage(failing)
    _wait_until(lambda: "daemon unavailable" in page.notice.text)
    assert not page.save_auto_btn.isEnabled()

    controller = FakeProfilesController()
    page = _page(controller)
    page.apply_btn.click()
    before = controller.list_calls
    controller.refresh_callbacks[0]()
    assert controller.list_calls == before
    controller.deferred_futures[0].set_result({"results": {"a": {}}})
    assert controller.list_calls > before

    page.apply_btn.click()
    sip.delete(page)
    worker = threading.Thread(
        target=controller.deferred_futures[1].set_result, args=({"results": {}},)
    )
    worker.start()
    worker.join(timeout=2)
    qapp.processEvents()


def test_window_offers_only_known_safe_settings_for_a_profile(qapp: QApplication) -> None:
    window, _controllers, _profiles = build_window("fan_curve")
    settings = window.current_settings()
    assert set(settings) == {"performance", "battery", "system_controls"}
    assert settings["battery"] == {"charge_limit": 80, "super_battery": False}
    window, _controllers, _profiles = build_window("lighting_known")
    assert window.current_settings()["lighting"]["effect"] == "wave"
