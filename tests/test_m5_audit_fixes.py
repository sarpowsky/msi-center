from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from msi_trivial_module import RecordingAuthorizer, TrivialModule

from msi_center.backends.host import HostSystem
from msi_center.core.errors import NotAuthorizedError, ValidationError
from msi_center.core.modules import ModuleRegistry
from msi_center.core.service import DaemonService
from msi_center.core.stores import ProfileStore, StateStore
from msi_center.modules.battery import BatteryModule
from msi_center.modules.lighting import LightingModule
from msi_center.modules.performance import PerformanceModule


def _service(
    root: Path,
    modules: list[Any],
    *,
    auth: RecordingAuthorizer | None = None,
    signals: list[tuple[str, tuple[Any, ...]]] | None = None,
) -> tuple[DaemonService, RecordingAuthorizer, list[tuple[str, tuple[Any, ...]]]]:
    authorizer = auth or RecordingAuthorizer()
    recorded = signals if signals is not None else []
    service = DaemonService(
        host=HostSystem(root=root),
        registry=ModuleRegistry(modules),
        authorizer=authorizer,
        signal_sink=lambda name, args: recorded.append((name, args)),
    )
    return service, authorizer, recorded


def test_set_boot_restore_and_auto_switch_gate_experimental_referenced_profiles(
    reference_root: Path,
) -> None:
    allowed, allowed_auth, _ = _service(reference_root, [TrivialModule()])
    asyncio.run(
        allowed.save_profile(
            "exp", {"modules": {"trivial": {"ec_curve": [1, 2]}}}, ":1.1"
        )
    )
    assert allowed_auth.calls == [
        ("org.msicenter.profiles", ":1.1"),
        ("org.msicenter.experimental", ":1.1"),
    ]

    denied, denied_auth, _ = _service(
        reference_root,
        [TrivialModule()],
        auth=RecordingAuthorizer(denied_actions={"org.msicenter.experimental"}),
    )
    with pytest.raises(NotAuthorizedError):
        asyncio.run(
            denied.set_boot_restore({"profile": "exp", "modules": {}}, ":1.2")
        )
    assert denied_auth.calls == [
        ("org.msicenter.apply", ":1.2"),
        ("org.msicenter.experimental", ":1.2"),
    ]
    assert denied.get_boot_restore() == {"profile": None, "modules": {}}

    denied_auth.calls.clear()
    with pytest.raises(NotAuthorizedError):
        asyncio.run(denied.set_auto_switch({"on_ac": "exp"}, ":1.3"))
    assert denied_auth.calls == [
        ("org.msicenter.apply", ":1.3"),
        ("org.msicenter.experimental", ":1.3"),
    ]
    assert denied.get_auto_switch() == {}

    allowed_auth.calls.clear()
    restore = asyncio.run(
        allowed.set_boot_restore({"profile": "exp", "modules": {}}, ":1.4")
    )
    assert restore["profile"] == "exp"
    assert allowed_auth.calls == [
        ("org.msicenter.apply", ":1.4"),
        ("org.msicenter.experimental", ":1.4"),
    ]
    allowed_auth.calls.clear()
    rules = asyncio.run(allowed.set_auto_switch({"on_ac": "exp"}, ":1.5"))
    assert rules == {"on_ac": "exp"}
    assert allowed_auth.calls == [
        ("org.msicenter.apply", ":1.5"),
        ("org.msicenter.experimental", ":1.5"),
    ]


def test_auto_switch_rule_wins_over_boot_and_resume_restore(
    healthy_root: Path,
) -> None:
    service, _auth, _signals = _service(healthy_root, [BatteryModule()])
    asyncio.run(
        service.save_profile(
            "bootp", {"modules": {"battery": {"charge_limit": 60}}}, ":1.1"
        )
    )
    asyncio.run(
        service.save_profile(
            "rulep", {"modules": {"battery": {"charge_limit": 90}}}, ":1.1"
        )
    )
    asyncio.run(service.set_auto_switch({"on_ac": "rulep"}, ":1.2"))
    asyncio.run(service.set_boot_restore({"profile": "bootp", "modules": {}}, ":1.3"))

    asyncio.run(
        service.restore_on_boot(
            wait_timeout=0.05, retry_interval=0.01, evaluate=True
        )
    )
    limit_path = (
        healthy_root
        / "sys/class/power_supply/BAT1/charge_control_end_threshold"
    )
    assert limit_path.read_text().strip() == "90"

    asyncio.run(
        service.restore_after_resume(
            wait_timeout=0.05, retry_interval=0.01, evaluate=True
        )
    )
    assert limit_path.read_text().strip() == "90"


def test_resume_restores_last_applied_state_over_boot_profile_when_no_rule(
    healthy_root: Path,
) -> None:
    service, _auth, _signals = _service(healthy_root, [BatteryModule()])
    asyncio.run(
        service.save_profile(
            "bootp", {"modules": {"battery": {"charge_limit": 60}}}, ":1.1"
        )
    )
    asyncio.run(service.set_boot_restore({"profile": "bootp", "modules": {}}, ":1.2"))
    asyncio.run(service.apply("battery", {"charge_limit": 80}, None, ":1.3"))
    asyncio.run(
        service.restore_after_resume(
            wait_timeout=0.05, retry_interval=0.01, evaluate=True
        )
    )
    limit_path = (
        healthy_root
        / "sys/class/power_supply/BAT1/charge_control_end_threshold"
    )
    assert limit_path.read_text().strip() == "80"


def test_pending_restore_retry_only_applies_pending_modules_and_preserves_manual_apply(
    healthy_root: Path,
) -> None:
    StateStore(HostSystem(root=healthy_root)).set(
        "boot_restore",
        {
            "profile": None,
            "modules": {
                "performance": {"shift_mode": "sport"},
                "battery": {"charge_limit": 60},
            },
        },
    )
    base = healthy_root / "sys/devices/platform/msi-ec"
    backup = healthy_root / "msi-ec-backup"
    base.rename(backup)
    service, _auth, _signals = _service(
        healthy_root, [PerformanceModule(), BatteryModule()]
    )
    result = asyncio.run(
        service.restore_on_boot(wait_timeout=0.05, retry_interval=0.01)
    )
    assert result["pending"] == ["performance"]
    limit_path = (
        healthy_root
        / "sys/class/power_supply/BAT1/charge_control_end_threshold"
    )
    assert limit_path.read_text().strip() == "60"

    asyncio.run(service.apply("battery", {"charge_limit": 80}, None, ":1.1"))
    assert limit_path.read_text().strip() == "80"

    backup.rename(base)
    service.rescan()
    asyncio.run(service.process_post_snapshot())
    status = service.get_restore_status()
    assert status["state"] == "applied"
    assert status["pending"] == []
    assert (
        healthy_root / "sys/devices/platform/msi-ec/shift_mode"
    ).read_text().strip() == "sport"
    assert limit_path.read_text().strip() == "80"


def test_pending_restore_retries_are_capped(healthy_root: Path) -> None:
    from msi_center.core.service import MAX_RESTORE_RETRIES

    StateStore(HostSystem(root=healthy_root)).set(
        "boot_restore",
        {"profile": None, "modules": {"performance": {"shift_mode": "sport"}}},
    )
    base = healthy_root / "sys/devices/platform/msi-ec"
    backup = healthy_root / "msi-ec-backup"
    base.rename(backup)
    service, _auth, _signals = _service(healthy_root, [PerformanceModule()])
    initial = asyncio.run(
        service.restore_on_boot(wait_timeout=0.02, retry_interval=0.01)
    )
    assert initial["pending"] == ["performance"]
    asyncio.run(service.restore_on_boot(wait_timeout=0.0, retry_interval=0.01))
    for _ in range(MAX_RESTORE_RETRIES + 5):
        asyncio.run(service.process_post_snapshot())
    status = service.get_restore_status()
    assert status["pending"] == ["performance"]
    assert status.get("retries", 0) <= MAX_RESTORE_RETRIES


def test_explicit_manual_apply_clears_pending_restore_for_module(
    reference_root: Path,
) -> None:
    module = TrivialModule()
    service, _auth, _signals = _service(reference_root, [module])
    asyncio.run(
        service.set_boot_restore(
            {"profile": None, "modules": {"trivial": {"value": 7}}}, ":1.1"
        )
    )
    module._available = False
    service.rescan()
    pending_result = asyncio.run(
        service.restore_on_boot(wait_timeout=0.02, retry_interval=0.01)
    )
    assert pending_result["pending"] == ["trivial"]

    module._available = True
    service.rescan()
    asyncio.run(service.apply("trivial", {"value": 9}, None, ":1.2"))
    asyncio.run(service.process_post_snapshot())
    assert service.get_state("trivial")["value"] == 9
    assert service.get_restore_status()["pending"] == []


def test_concurrent_evaluate_automation_is_serialized(healthy_root: Path) -> None:
    signals: list[tuple[str, tuple[Any, ...]]] = []
    service, _auth, _ = _service(
        healthy_root, [PerformanceModule()], signals=signals
    )
    asyncio.run(
        service.save_profile(
            "gaming", {"modules": {"performance": {"shift_mode": "turbo"}}}, ":1.1"
        )
    )
    asyncio.run(service.set_auto_switch({"on_ac": "gaming"}, ":1.2"))

    async def scenario() -> list[dict[str, Any]]:
        return list(
            await asyncio.gather(
                service.evaluate_automation(),
                service.evaluate_automation(),
            )
        )

    results = asyncio.run(scenario())
    assert [item["triggered"] for item in results] == [True, False]
    triggered = [name for name, _ in signals if name == "AutoSwitchTriggered"]
    assert len(triggered) == 1
    assert (
        healthy_root / "sys/devices/platform/msi-ec/shift_mode"
    ).read_text().strip() == "turbo"


def test_auto_switch_all_skipped_retries_and_does_not_switch_active_profile(
    reference_root: Path,
) -> None:
    module = TrivialModule()
    service, _auth, signals = _service(reference_root, [module])
    asyncio.run(
        service.save_profile(
            "work", {"modules": {"trivial": {"value": 42}}}, ":1.1"
        )
    )
    asyncio.run(service.set_auto_switch({"on_ac": "work"}, ":1.2"))
    module._available = False
    service.rescan()
    first = asyncio.run(service.evaluate_automation())
    assert first["result"]["results"] == {}
    profiles = {item["name"]: item for item in service.list_profiles()}
    assert profiles["work"]["active"] is False
    assert not any(name == "ActiveProfileChanged" for name, _ in signals)

    module._available = True
    service.rescan()
    second = asyncio.run(service.evaluate_automation())
    assert second["triggered"] is True
    assert second["result"]["results"]["trivial"]["applied"] == {"value": 42}
    assert service.get_state("trivial")["value"] == 42
    profiles = {item["name"]: item for item in service.list_profiles()}
    assert profiles["work"]["active"] is True


def test_empty_builtin_profile_warns_and_does_not_switch_active(
    reference_root: Path,
) -> None:
    service, _auth, signals = _service(reference_root, [TrivialModule()])
    result = asyncio.run(service.apply_profile("quiet", None, ":1.1"))
    assert result["results"] == {}
    assert result["errors"] == []
    assert any("no applicable settings" in warning for warning in result["warnings"])
    assert not any(name == "ActiveProfileChanged" for name, _ in signals)
    profiles = {item["name"]: item for item in service.list_profiles()}
    assert profiles["quiet"]["active"] is False


def test_active_profile_exposed_in_list_and_get_and_cleared_on_delete(
    healthy_root: Path,
) -> None:
    service, _auth, _signals = _service(healthy_root, [PerformanceModule()])
    asyncio.run(
        service.save_profile(
            "gaming", {"modules": {"performance": {"shift_mode": "sport"}}}, ":1.1"
        )
    )
    asyncio.run(service.apply_profile("gaming", None, ":1.2"))
    by_name = {item["name"]: item for item in service.list_profiles()}
    assert by_name["gaming"]["active"] is True
    assert by_name["balanced"]["active"] is False
    assert service.get_profile("gaming")["active"] is True
    assert service.get_profile("balanced")["active"] is False

    asyncio.run(service.delete_profile("gaming", ":1.3"))
    assert "gaming" not in {item["name"] for item in service.list_profiles()}
    state = json.loads((healthy_root / "var/lib/msi-center/state.json").read_text())
    assert "active_profile" not in state


def test_delete_profile_refused_when_referenced_by_automation_or_boot_restore(
    healthy_root: Path,
) -> None:
    service, auth, _signals = _service(healthy_root, [PerformanceModule()])
    asyncio.run(
        service.save_profile(
            "gaming", {"modules": {"performance": {"shift_mode": "sport"}}}, ":1.1"
        )
    )
    asyncio.run(service.set_auto_switch({"on_ac": "gaming"}, ":1.2"))
    auth.calls.clear()
    with pytest.raises(ValidationError, match="automation"):
        asyncio.run(service.delete_profile("gaming", ":1.3"))
    assert auth.calls == []
    asyncio.run(service.set_auto_switch({}, ":1.4"))

    asyncio.run(service.set_boot_restore({"profile": "gaming", "modules": {}}, ":1.5"))
    auth.calls.clear()
    with pytest.raises(ValidationError, match="boot"):
        asyncio.run(service.delete_profile("gaming", ":1.6"))
    assert auth.calls == []
    asyncio.run(service.set_boot_restore({"profile": None, "modules": {}}, ":1.7"))
    assert asyncio.run(service.delete_profile("gaming", ":1.8")) == {"deleted": "gaming"}


def test_apply_profile_skips_stale_invalid_module_with_warning(
    healthy_root: Path,
) -> None:
    service, auth, _signals = _service(
        healthy_root, [PerformanceModule(), BatteryModule()]
    )
    ProfileStore(HostSystem(root=healthy_root)).save_profile(
        "stale",
        {
            "modules": {
                "performance": {"shift_mode": "bogus"},
                "battery": {"charge_limit": 70},
            }
        },
    )
    result = asyncio.run(service.apply_profile("stale", None, ":1.1"))
    assert result["errors"] == []
    assert result["results"]["battery"]["applied"] == {"charge_limit": 70}
    assert any(
        "performance" in warning and "invalid" in warning
        for warning in result["warnings"]
    )
    assert auth.calls == [("org.msicenter.apply", ":1.1")]


def test_save_profile_rejects_lighting_steady_color_zone_mismatch(
    healthy_root: Path,
) -> None:
    class FakeTransport:
        def send_feature_report(self, data: bytes) -> int:
            return len(data)

        def close(self) -> None:
            pass

    service, auth, _signals = _service(
        healthy_root,
        [LightingModule(transport_factory=lambda vid, pid: FakeTransport())],
    )
    with pytest.raises(ValidationError):
        asyncio.run(
            service.save_profile(
                "badlights",
                {
                    "modules": {
                        "lighting": {
                            "effect": "steady",
                            "colors": [[1, 2, 3], [4, 5, 6]],
                            "zone_mask": 15,
                        }
                    }
                },
                ":1.1",
            )
        )
    assert auth.calls == []


def test_daemon_startup_auto_switch_rule_wins_over_boot_restore(
    healthy_root: Path,
    daemon_factory: Any,
    private_bus: str,
) -> None:
    import time

    from msi_center.clients.dbus_client import DaemonClient
    from msi_center.core.stores import AutomationStore

    host = HostSystem(root=healthy_root)
    store = ProfileStore(host)
    store.save_profile(
        "bootp", {"modules": {"battery": {"charge_limit": 60}}}
    )
    store.save_profile(
        "rulep", {"modules": {"battery": {"charge_limit": 90}}}
    )
    AutomationStore(host).save({"on_ac": "rulep"})
    StateStore(host).set(
        "boot_restore", {"profile": "bootp", "modules": {}}
    )
    limit_path = (
        healthy_root
        / "sys/class/power_supply/BAT1/charge_control_end_threshold"
    )
    daemon_factory(healthy_root)
    deadline = time.time() + 5.0
    while time.time() < deadline:
        if limit_path.read_text().strip() == "90":
            break
        time.sleep(0.05)
    assert limit_path.read_text().strip() == "90"

    async def scenario() -> dict[str, Any]:
        client = await DaemonClient.connect(private_bus)
        try:
            profiles = await client.list_profiles()
            return {item["name"]: item for item in profiles}
        finally:
            await client.close()

    profiles = asyncio.run(scenario())
    assert profiles["rulep"]["active"] is True


def test_rescan_coordinator_runs_apply_snapshot_off_event_loop_thread() -> None:
    import threading

    from msi_center.daemon.rescan import RescanCoordinator

    class FakeService:
        def __init__(self) -> None:
            self.thread_ids: list[int] = []

        def collect_snapshot_data(self) -> str:
            self.thread_ids.append(threading.get_ident())
            return "snap"

        def apply_snapshot(self, snapshot: str) -> dict[str, Any]:
            self.thread_ids.append(threading.get_ident())
            return {"changed": False, "modules": {}}

    async def scenario() -> tuple[int, list[int]]:
        service = FakeService()
        coordinator = RescanCoordinator(service, min_interval=0.0)  # type: ignore[arg-type]
        await coordinator.request()
        await coordinator.close()
        return threading.get_ident(), service.thread_ids

    loop_thread, worker_threads = asyncio.run(scenario())
    assert worker_threads and all(tid != loop_thread for tid in worker_threads)
