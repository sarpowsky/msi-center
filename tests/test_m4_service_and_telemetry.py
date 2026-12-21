from __future__ import annotations

import asyncio
import json
import threading
from pathlib import Path
from typing import Any

import pytest
from msi_test_helpers import write_text
from msi_trivial_module import RecordingAuthorizer, TrivialModule

from msi_center.backends.host import HostSystem
from msi_center.backends.msi_ec import MSI_EC_BASE
from msi_center.core.errors import UnavailableError, ValidationError
from msi_center.core.modules import ModuleRegistry
from msi_center.core.service import DaemonService
from msi_center.core.snapshot import collect_snapshot, collect_telemetry
from msi_center.daemon.telemetry import TelemetryPoller
from msi_center.modules import builtin_modules
from msi_center.modules.battery import BatteryModule
from msi_center.modules.performance import PerformanceModule
from msi_center.modules.system import SystemModule


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def _service(
    root: Path,
    modules: list[Any] | None = None,
    *,
    min_interval: float = 0.0,
    clock: _Clock | None = None,
    signals: list[tuple[str, tuple[Any, ...]]] | None = None,
) -> tuple[DaemonService, RecordingAuthorizer, list[tuple[str, tuple[Any, ...]]]]:
    auth = RecordingAuthorizer()
    recorded = signals if signals is not None else []
    default_modules: list[Any] = [PerformanceModule(), BatteryModule(), SystemModule()]
    service = DaemonService(
        host=HostSystem(root=root),
        registry=ModuleRegistry(modules if modules is not None else default_modules),
        authorizer=auth,
        signal_sink=lambda name, args: recorded.append((name, args)),
        telemetry_min_interval=min_interval,
        clock=clock,
    )
    return service, auth, recorded


def test_builtin_modules_contains_m4_modules() -> None:
    modules = builtin_modules()
    assert [module.name for module in modules] == [
        "lighting",
        "performance",
        "battery",
        "system_controls",
        "fan_thermal",
        "system",
    ]
    assert all(module.provides_ui for module in modules)


def test_service_exposes_m4_modules_and_writes_through_polkit(healthy_root: Path) -> None:
    service, auth, signals = _service(healthy_root)
    by_id = {module["id"]: module for module in service.list_modules()}
    assert by_id["performance"]["status"] == "available"
    assert by_id["battery"]["status"] == "available"
    assert by_id["system"]["status"] == "available"
    assert by_id["performance"]["capabilities"]["performance.shift_mode"]["choices"] == [
        "eco",
        "comfort",
        "sport",
        "turbo",
    ]
    assert by_id["system"]["requires"] == ["dmi", "hwmon"]

    schema = service.get_schema("performance")
    assert [item["key"] for item in schema["settings"]] == [
        "shift_mode",
        "fan_mode",
        "cooler_boost",
    ]
    result = asyncio.run(
        service.apply("performance", {"shift_mode": "sport"}, None, ":1.5")
    )
    assert result["applied"] == {"shift_mode": "sport"}
    assert result["read_back"] == {"shift_mode": "sport"}
    assert result["verification"] == "read_back"
    assert auth.calls == [("org.msicenter.apply", ":1.5")]
    state = json.loads((healthy_root / "var/lib/msi-center/state.json").read_text())
    assert state["modules"]["performance"] == {"shift_mode": "sport"}
    module_signal = [item for item in signals if item[0] == "ModuleStateChanged"]
    assert module_signal
    assert module_signal[-1][1][0] == "performance"
    assert json.loads(module_signal[-1][1][1])["settings"]["shift_mode"] == "sport"

    battery_result = asyncio.run(
        service.apply("battery", {"charge_limit": 70}, None, ":1.6")
    )
    assert battery_result["applied"] == {"charge_limit": 70}
    assert auth.calls[-1] == ("org.msicenter.apply", ":1.6")
    with pytest.raises(ValidationError):
        asyncio.run(service.apply("battery", {"charge_limit": 150}, None, ":1.7"))
    with pytest.raises(ValidationError):
        asyncio.run(service.apply("performance", {"shift_mode": "bogus"}, None, ":1.7"))


def test_service_reference_root_modules_unavailable_with_reason(reference_root: Path) -> None:
    service, auth, signals = _service(reference_root)
    by_id = {module["id"]: module for module in service.list_modules()}
    assert by_id["performance"]["status"] == "unavailable"
    assert by_id["performance"]["reason"] == "msi_ec_unsupported_firmware"
    assert by_id["battery"]["status"] == "unavailable"
    assert by_id["battery"]["reason"] == "msi_ec_unsupported_firmware"
    assert by_id["system"]["status"] == "available"
    with pytest.raises(UnavailableError):
        asyncio.run(service.apply("performance", {"shift_mode": "eco"}, None, ":1.1"))
    assert auth.calls == []
    assert signals == []
    state = service.get_state("system")
    assert state["performance"]["shift_mode"] is None
    assert state["status"] == "available"


def test_service_profiles_and_boot_restore_validate_dynamic_schemas(healthy_root: Path) -> None:
    service, auth, _signals = _service(healthy_root)
    saved = asyncio.run(
        service.save_profile(
            "gaming",
            {
                "modules": {
                    "performance": {"shift_mode": "turbo", "cooler_boost": True},
                    "battery": {"charge_limit": 80},
                }
            },
            ":1.9",
        )
    )
    assert saved["modules"]["performance"]["shift_mode"] == "turbo"
    with pytest.raises(ValidationError):
        asyncio.run(
            service.save_profile(
                "bad", {"modules": {"performance": {"shift_mode": "nope"}}}, ":1.9"
            )
        )
    applied = asyncio.run(service.apply_profile("gaming", {}, ":1.10"))
    assert applied["errors"] == []
    assert applied["results"]["performance"]["applied"] == {
        "shift_mode": "turbo",
        "cooler_boost": True,
    }
    assert applied["results"]["battery"]["applied"] == {"charge_limit": 80}

    restore = asyncio.run(
        service.set_boot_restore(
            {"profile": None, "modules": {"battery": {"super_battery": True}}}, ":1.11"
        )
    )
    assert restore["modules"]["battery"] == {"super_battery": True}
    with pytest.raises(ValidationError):
        asyncio.run(
            service.set_boot_restore(
                {"profile": None, "modules": {"battery": {"charge_limit": "80"}}}, ":1.11"
            )
        )
    assert auth.calls == [
        ("org.msicenter.profiles", ":1.9"),
        ("org.msicenter.apply", ":1.10"),
        ("org.msicenter.apply", ":1.11"),
    ]


def test_apply_telemetry_updates_dashboard_and_throttles_signals(healthy_root: Path) -> None:
    clock = _Clock()
    signals: list[tuple[str, tuple[Any, ...]]] = []
    service, _auth, _ = _service(
        healthy_root,
        [SystemModule()],
        min_interval=5.0,
        clock=clock,
        signals=signals,
    )
    initial = service.get_state("system")
    assert initial["temperatures"]
    assert not [s for s in signals if s[0] == "ModuleStateChanged"]

    write_text(healthy_root, f"{MSI_EC_BASE}/cpu/realtime_temperature", "61\n")
    host = HostSystem(root=healthy_root)
    clock.now = 1.0
    result = service.apply_telemetry(collect_snapshot(host))
    assert result["changed"] is False
    # Suppressed by throttle window (last emit at t=0, min interval 5).
    assert not [s for s in signals if s[0] == "ModuleStateChanged"]
    assert service.get_state("system")["temperatures"]

    # Next poll within window still suppressed, but state is cached/latest.
    clock.now = 2.0
    service.apply_telemetry(collect_snapshot(host))
    assert not [s for s in signals if s[0] == "ModuleStateChanged"]

    # Once the throttle window elapses the pending change is emitted once.
    clock.now = 6.0
    service.apply_telemetry(collect_snapshot(host))
    system_signals = [
        s for s in signals if s[0] == "ModuleStateChanged" and s[1][0] == "system"
    ]
    assert len(system_signals) == 1
    payload = json.loads(system_signals[0][1][1])
    assert {
        "chip": "msi_ec",
        "label": "CPU",
        "value_c": 61,
        "source": "msi_ec/cpu",
    } in payload["temperatures"]

    # No further emission when telemetry is unchanged.
    clock.now = 20.0
    service.apply_telemetry(collect_snapshot(host))
    system_signals = [
        s for s in signals if s[0] == "ModuleStateChanged" and s[1][0] == "system"
    ]
    assert len(system_signals) == 1


def test_apply_telemetry_structural_change_emits_device_changed(healthy_root: Path) -> None:
    signals: list[tuple[str, tuple[Any, ...]]] = []
    service, _auth, _ = _service(healthy_root, [SystemModule()], signals=signals)
    write_text(healthy_root, f"{MSI_EC_BASE}/available_fan_modes", "auto\nsilent\n")
    result = service.apply_telemetry(collect_snapshot(HostSystem(root=healthy_root)))
    assert result["changed"] is True
    assert ("DeviceChanged", ()) in signals
    assert service.get_state("system")["warnings"] is not None


def test_mutable_performance_value_does_not_emit_device_changed(healthy_root: Path) -> None:
    signals: list[tuple[str, tuple[Any, ...]]] = []
    service, _auth, _ = _service(healthy_root, [SystemModule()], signals=signals)
    write_text(healthy_root, f"{MSI_EC_BASE}/shift_mode", "turbo\n")
    result = service.apply_telemetry(collect_snapshot(HostSystem(root=healthy_root)))
    assert result["changed"] is False
    assert ("DeviceChanged", ()) not in signals
    assert service.get_state("system")["performance"]["shift_mode"] == "turbo"


def test_collect_telemetry_refreshes_volatile_fields_without_static_probes(
    healthy_root: Path, monkeypatch
) -> None:
    import msi_center.backends.msi_ec as msi_ec_backend
    import msi_center.core.snapshot as snapshot_module

    host = HostSystem(root=healthy_root)
    base = collect_snapshot(host)
    write_text(healthy_root, f"{MSI_EC_BASE}/cpu/realtime_temperature", "64\n")
    write_text(healthy_root, f"{MSI_EC_BASE}/shift_mode", "sport\n")
    write_text(healthy_root, "/sys/class/power_supply/BAT1/capacity", "66\n")

    def forbidden(*args: object, **kwargs: object) -> object:
        raise AssertionError("static probe must not run during telemetry polling")

    for name in (
        "read_dmi",
        "load_board_profile",
        "probe_ec_sys",
        "enumerate_hidraw",
        "read_leds",
        "probe_tools",
        "scan_legacy_udev_rules",
        "scan_legacy_paths",
    ):
        monkeypatch.setattr(snapshot_module, name, forbidden)
    for name in (
        "find_module_file",
        "read_module_version",
        "is_module_loaded",
        "modules_load_names",
    ):
        monkeypatch.setattr(msi_ec_backend, name, forbidden)

    refreshed = collect_telemetry(host, base)
    assert refreshed.identity == base.identity
    assert refreshed.board_profile == base.board_profile
    assert refreshed.hidraw_devices == base.hidraw_devices
    assert refreshed.tools == base.tools
    assert refreshed.msi_ec.cpu_temperature_c == 64
    assert refreshed.msi_ec.attributes["shift_mode"] == "sport"
    assert refreshed.batteries[0].capacity_percent == 66
    assert base.msi_ec.cpu_temperature_c == 50


def test_apply_telemetry_discards_stale_generation(healthy_root: Path) -> None:
    service, _auth, _ = _service(healthy_root, [SystemModule()])
    write_text(healthy_root, f"{MSI_EC_BASE}/cpu/realtime_temperature", "61\n")
    stale_snapshot, old_generation = service.collect_telemetry_data()
    write_text(healthy_root, f"{MSI_EC_BASE}/cpu/realtime_temperature", "70\n")
    service.rescan()
    result = service.apply_telemetry(stale_snapshot, old_generation)
    assert result["stale"] is True
    assert result["changed"] is False
    temperatures = service.get_state("system")["temperatures"]
    assert {
        "chip": "msi_ec",
        "label": "CPU",
        "value_c": 70,
        "source": "msi_ec/cpu",
    } in temperatures


def test_telemetry_poller_polls_periodically_off_event_loop_and_stops() -> None:
    class FakeService:
        def __init__(self) -> None:
            self.collected = 0
            self.applied: list[tuple[int, int]] = []
            self.collect_threads: list[int] = []
            self.apply_threads: list[int] = []

        def collect_telemetry_data(self) -> tuple[int, int]:
            self.collect_threads.append(threading.get_ident())
            self.collected += 1
            return self.collected, 7

        def apply_telemetry(self, snapshot: int, generation: int | None = None) -> dict[str, Any]:
            self.apply_threads.append(threading.get_ident())
            self.applied.append((snapshot, int(generation or 0)))
            return {"changed": False}

    async def scenario() -> None:
        main_thread = threading.get_ident()
        service = FakeService()
        poller = TelemetryPoller(service, interval=0.02)  # type: ignore[arg-type]
        await poller.start()
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 2.0
        while len(service.applied) < 3 and loop.time() < deadline:
            await asyncio.sleep(0.01)
        await poller.stop()
        assert len(service.applied) >= 3
        assert service.applied[:3] == [(1, 7), (2, 7), (3, 7)]
        assert all(tid != main_thread for tid in service.collect_threads)
        assert all(tid != main_thread for tid in service.apply_threads)
        count = len(service.applied)
        await asyncio.sleep(0.05)
        assert len(service.applied) == count

    asyncio.run(scenario())


def test_service_dashboard_recovers_from_degraded_via_telemetry(
    tmp_path: Path,
) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    service, _auth, signals = _service(empty, [SystemModule()])
    assert service.list_modules()[0]["status"] == "degraded"
    assert service.get_state("system")["status"] == "degraded"
    write_text(empty, "/sys/class/hwmon/hwmon0/name", "coretemp\n")
    write_text(empty, "/sys/class/hwmon/hwmon0/temp1_input", "51000\n")
    snapshot = collect_snapshot(HostSystem(root=empty))
    service.apply_telemetry(snapshot)
    assert service.list_modules()[0]["status"] == "available"
    assert service.get_state("system")["status"] == "available"
    assert any(
        name == "ModuleStateChanged" and args[0] == "system" for name, args in signals
    )


def test_apply_refreshes_snapshot_and_dashboard_without_device_changed(
    healthy_root: Path,
) -> None:
    signals: list[tuple[str, tuple[Any, ...]]] = []
    service, _auth, _ = _service(
        healthy_root,
        [PerformanceModule(), SystemModule()],
        min_interval=0.0,
        signals=signals,
    )
    assert service.get_state("system")["performance"]["shift_mode"] == "comfort"
    result = asyncio.run(
        service.apply("performance", {"shift_mode": "sport"}, None, ":1.1")
    )
    assert result["applied"] == {"shift_mode": "sport"}
    assert service.get_state("system")["performance"]["shift_mode"] == "sport"
    assert service.get_status()["msi_ec"]["attributes"]["shift_mode"] == "sport"
    module_signal = [item for item in signals if item[0] == "ModuleStateChanged"]
    assert module_signal[-1][1][0] == "performance"

    snapshot, generation = service.collect_telemetry_data()
    telemetry_result = service.apply_telemetry(snapshot, generation)
    assert telemetry_result["changed"] is False
    assert ("DeviceChanged", ()) not in signals


def test_apply_profile_runs_module_io_off_event_loop(tmp_path: Path) -> None:
    main_threads: list[int] = []

    class ThreadRecordingModule(TrivialModule):
        def on_profile(self, settings: Any, options: Any) -> Any:
            main_threads.append(threading.get_ident())
            return super().on_profile(settings, options)

    async def scenario() -> int:
        service, _auth, _ = _service(tmp_path, [ThreadRecordingModule()])
        await service.save_profile("p1", {"modules": {"trivial": {"value": 3}}}, ":1.1")
        await service.apply_profile("p1", {}, ":1.2")
        return threading.get_ident()

    loop_thread = asyncio.run(scenario())
    assert main_threads and all(tid != loop_thread for tid in main_threads)


def test_telemetry_poller_survives_poll_errors() -> None:
    class FlakyService:
        def __init__(self) -> None:
            self.calls = 0
            self.applied: list[int] = []

        def collect_telemetry_data(self) -> tuple[int, int]:
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("transient failure")
            return self.calls, 0

        def apply_telemetry(self, snapshot: int, generation: int | None = None) -> dict[str, Any]:
            self.applied.append(snapshot)
            return {"changed": False}

    async def scenario() -> None:
        service = FlakyService()
        poller = TelemetryPoller(service, interval=0.01)  # type: ignore[arg-type]
        await poller.start()
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 2.0
        while not service.applied and loop.time() < deadline:
            await asyncio.sleep(0.01)
        await poller.stop()
        assert service.applied
        assert service.calls >= 2

    asyncio.run(scenario())


def test_telemetry_poller_applies_snapshots_off_event_loop_thread() -> None:
    async def scenario() -> None:
        main_thread = threading.get_ident()
        seen_threads: list[int] = []

        class FakeService:
            def collect_telemetry_data(self) -> tuple[int, int]:
                return 1, 0

            def apply_telemetry(
                self, snapshot: int, generation: int | None = None
            ) -> dict[str, Any]:
                seen_threads.append(threading.get_ident())
                return {"changed": False}

        poller = TelemetryPoller(FakeService(), interval=60.0)  # type: ignore[arg-type]
        await poller.start()
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 2.0
        while not seen_threads and loop.time() < deadline:
            await asyncio.sleep(0.01)
        await poller.stop()
        assert seen_threads
        assert all(thread_id != main_thread for thread_id in seen_threads)

    asyncio.run(scenario())


def test_non_structural_telemetry_refreshes_battery_summary(healthy_root: Path) -> None:
    service, _auth, _signals = _service(
        healthy_root, [BatteryModule(), SystemModule()]
    )
    assert service.get_state("battery")["battery"][0]["capacity_percent"] == 75
    write_text(healthy_root, "/sys/class/power_supply/BAT1/capacity", "42\n")
    write_text(healthy_root, "/sys/class/power_supply/BAT1/status", "Charging\n")
    result = service.apply_telemetry(collect_snapshot(HostSystem(root=healthy_root)))
    assert result["changed"] is False
    battery = service.get_state("battery")["battery"][0]
    assert battery["capacity_percent"] == 42
    assert battery["status"] == "Charging"
    assert service.get_state("system")["battery"][0]["capacity_percent"] == 42
