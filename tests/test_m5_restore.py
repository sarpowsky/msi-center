from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

from msi_test_helpers import add_hidraw, write_text
from msi_trivial_module import RecordingAuthorizer, TrivialModule

from msi_center.backends.host import HostSystem
from msi_center.clients.dbus_client import DaemonClient
from msi_center.core.modules import ModuleRegistry
from msi_center.core.service import DaemonService
from msi_center.core.stores import ProfileStore, StateStore
from msi_center.modules.battery import BatteryModule
from msi_center.modules.lighting import LightingModule
from msi_center.modules.performance import PerformanceModule


class FakeTransport:
    def __init__(self) -> None:
        self.packets: list[bytes] = []
        self.closed = False

    def send_feature_report(self, data: bytes) -> int:
        self.packets.append(bytes(data))
        return len(data)

    def close(self) -> None:
        self.closed = True


class RecordingFactory:
    def __init__(self) -> None:
        self.transports: list[FakeTransport] = []

    def __call__(self, vid: int, pid: int) -> FakeTransport:
        transport = FakeTransport()
        self.transports.append(transport)
        return transport


def _service(
    root: Path,
    modules: list[Any],
    signals: list[tuple[str, tuple[Any, ...]]] | None = None,
) -> tuple[DaemonService, RecordingAuthorizer, list[tuple[str, tuple[Any, ...]]]]:
    auth = RecordingAuthorizer()
    recorded = signals if signals is not None else []
    service = DaemonService(
        host=HostSystem(root=root),
        registry=ModuleRegistry(modules),
        authorizer=auth,
        signal_sink=lambda name, args: recorded.append((name, args)),
    )
    return service, auth, recorded


def test_restore_on_boot_is_idle_without_config_and_reports_status(
    healthy_root: Path,
) -> None:
    service, auth, _signals = _service(healthy_root, [PerformanceModule()])
    assert service.get_restore_status()["state"] == "idle"
    result = asyncio.run(
        service.restore_on_boot(wait_timeout=0.05, retry_interval=0.01)
    )
    assert result["state"] == "idle"
    assert result["pending"] == []
    assert auth.calls == []
    assert not (healthy_root / "var/lib/msi-center/state.json").exists()


def test_restore_on_boot_applies_profile_and_explicit_modules_without_polkit(
    healthy_root: Path,
) -> None:
    factory = RecordingFactory()
    lighting = LightingModule(transport_factory=factory)
    service, auth, signals = _service(
        healthy_root,
        [PerformanceModule(), BatteryModule(), lighting],
    )
    asyncio.run(
        service.save_profile(
            "night",
            {
                "modules": {
                    "performance": {"shift_mode": "sport"},
                    "battery": {"charge_limit": 70},
                    "lighting": {
                        "effect": "steady",
                        "colors": [[0, 0, 255]],
                        "zone_mask": 15,
                    },
                }
            },
            ":1.1",
        )
    )
    asyncio.run(
        service.set_boot_restore(
            {
                "profile": "night",
                "modules": {
                    "performance": {"cooler_boost": True},
                    "battery": {"charge_limit": 60},
                },
            },
            ":1.2",
        )
    )
    auth.calls.clear()
    signals.clear()

    result = asyncio.run(
        service.restore_on_boot(wait_timeout=0.05, retry_interval=0.01)
    )
    assert result["state"] == "applied"
    assert result["pending"] == []
    assert result["errors"] == []
    assert auth.calls == []
    assert (
        healthy_root / "sys/devices/platform/msi-ec/shift_mode"
    ).read_text().strip() == "sport"
    assert (
        healthy_root / "sys/devices/platform/msi-ec/cooler_boost"
    ).read_text().strip() == "on"
    assert (
        healthy_root / "sys/class/power_supply/BAT1/charge_control_end_threshold"
    ).read_text().strip() == "60"
    assert factory.transports and factory.transports[-1].packets
    assert ("ActiveProfileChanged", ("night",)) in signals
    assert service.get_restore_status()["state"] == "applied"


def test_restore_precedence_between_persisted_settings_profile_and_explicit_modules(
    healthy_root: Path,
) -> None:
    config_path = write_text(
        healthy_root,
        "/etc/msi-center/config.toml",
        '[boot]\nfallback_profile = "fallbackp"\n',
    )
    config_before = config_path.read_text(encoding="utf-8")
    host = HostSystem(root=healthy_root)
    profile_store = ProfileStore(host)
    profile_store.save_profile(
        "fallbackp", {"modules": {"performance": {"shift_mode": "eco"}}}
    )
    profile_store.save_profile(
        "storedp", {"modules": {"performance": {"shift_mode": "sport"}}}
    )
    StateStore(host).set(
        "modules", {"performance": {"shift_mode": "comfort"}}
    )

    # Persisted state alone is restored when no boot config exists.
    service, _auth, _ = _service(healthy_root, [PerformanceModule()])
    assert service.get_boot_restore()["profile"] == "fallbackp"
    result = asyncio.run(
        service.restore_on_boot(wait_timeout=0.05, retry_interval=0.01)
    )
    assert result["state"] == "applied"
    # The /etc fallback profile overrides the persisted last-applied setting.
    assert (
        healthy_root / "sys/devices/platform/msi-ec/shift_mode"
    ).read_text().strip() == "eco"

    StateStore(host).set("modules", {"performance": {"shift_mode": "comfort"}})
    service2, _auth, _ = _service(healthy_root, [PerformanceModule()])
    asyncio.run(
        service2.set_boot_restore(
            {"profile": "storedp", "modules": {}}, ":1.1"
        )
    )
    result2 = asyncio.run(
        service2.restore_on_boot(wait_timeout=0.05, retry_interval=0.01)
    )
    assert result2["profile"] == "storedp"
    # API-set boot restore overrides the /etc fallback and never writes /etc.
    assert (
        healthy_root / "sys/devices/platform/msi-ec/shift_mode"
    ).read_text().strip() == "sport"
    assert config_path.read_text(encoding="utf-8") == config_before

    StateStore(host).set("modules", {"performance": {"shift_mode": "comfort"}})
    service3, _auth, _ = _service(healthy_root, [PerformanceModule()])
    asyncio.run(
        service3.set_boot_restore(
            {
                "profile": "storedp",
                "modules": {"performance": {"shift_mode": "turbo"}},
            },
            ":1.2",
        )
    )
    asyncio.run(
        service3.restore_on_boot(wait_timeout=0.05, retry_interval=0.01)
    )
    assert (
        healthy_root / "sys/devices/platform/msi-ec/shift_mode"
    ).read_text().strip() == "turbo"
    assert config_path.read_text(encoding="utf-8") == config_before


def test_restore_bounded_wait_marks_degraded_then_retries_on_device_changed(
    healthy_root: Path,
) -> None:
    host = HostSystem(root=healthy_root)
    StateStore(host).set(
        "boot_restore",
        {
            "profile": None,
            "modules": {
                "performance": {"shift_mode": "sport"},
                "battery": {"charge_limit": 65},
            },
        },
    )
    base = healthy_root / "sys/devices/platform/msi-ec"
    backup = healthy_root / "msi-ec-backup"
    base.rename(backup)
    service, _auth, signals = _service(
        healthy_root, [PerformanceModule(), BatteryModule()]
    )
    started = time.monotonic()
    result = asyncio.run(
        service.restore_on_boot(wait_timeout=0.08, retry_interval=0.01)
    )
    elapsed = time.monotonic() - started
    assert 0.05 <= elapsed < 1.0
    assert result["state"] == "degraded"
    assert result["pending"] == ["performance"]
    assert result["attempts"] >= 2
    # Available modules were still restored while the missing one is retried later.
    assert (
        healthy_root / "sys/class/power_supply/BAT1/charge_control_end_threshold"
    ).read_text().strip() == "65"

    backup.rename(base)
    service.rescan()
    signals.clear()
    asyncio.run(service.process_post_snapshot())
    status = service.get_restore_status()
    assert status["state"] == "applied"
    assert status["pending"] == []
    assert status["attempts"] >= 3
    assert (
        healthy_root / "sys/devices/platform/msi-ec/shift_mode"
    ).read_text().strip() == "sport"
    assert any(name == "AutoSwitchTriggered" for name, _ in signals) is False


def test_restore_missing_profile_warns_but_applies_persisted_settings(
    healthy_root: Path,
) -> None:
    host = HostSystem(root=healthy_root)
    service, auth, _ = _service(healthy_root, [PerformanceModule()])
    ProfileStore(host).save_profile(
        "temporary", {"modules": {"performance": {"shift_mode": "turbo"}}}
    )
    asyncio.run(
        service.set_boot_restore(
            {"profile": "temporary", "modules": {}}, ":1.1"
        )
    )
    auth.calls.clear()
    ProfileStore(host).delete_profile("temporary")
    StateStore(host).set("modules", {"performance": {"shift_mode": "eco"}})
    reloaded, _, _ = _service(healthy_root, [PerformanceModule()])
    result = asyncio.run(
        reloaded.restore_on_boot(wait_timeout=0.05, retry_interval=0.01)
    )
    assert result["state"] == "degraded"
    assert any("temporary" in warning for warning in result["warnings"])
    assert (
        healthy_root / "sys/devices/platform/msi-ec/shift_mode"
    ).read_text().strip() == "eco"


def test_resume_reprobes_changed_hidraw_node_reopens_transport_and_reapplies_state(
    healthy_root: Path,
) -> None:
    factory = RecordingFactory()
    signals: list[tuple[str, tuple[Any, ...]]] = []
    service, _auth, _ = _service(
        healthy_root,
        [LightingModule(transport_factory=factory), PerformanceModule()],
        signals=signals,
    )
    # Use the module instance registered in the registry.
    lighting = service._registry.get("lighting")
    assert isinstance(lighting, LightingModule)
    first = asyncio.run(
        service.apply(
            "lighting", {"effect": "off", "zone_mask": 15}, None, ":1.1"
        )
    )
    assert first["applied"]["effect"] == "off"
    assert len(factory.transports) == 1
    assert factory.transports[0].closed is True
    asyncio.run(
        service.set_boot_restore(
            {
                "profile": None,
                "modules": {
                    "lighting": {"effect": "off", "zone_mask": 15},
                    "performance": {"shift_mode": "sport"},
                },
            },
            ":1.2",
        )
    )
    # Simulate resume renumbering hidraw0 -> hidraw1.
    (healthy_root / "sys/class/hidraw/hidraw0/device/uevent").unlink()
    (healthy_root / "dev/hidraw0").unlink()
    add_hidraw(healthy_root, "hidraw1", node_mode=0o600)
    signals.clear()
    result = asyncio.run(
        service.restore_after_resume(wait_timeout=0.1, retry_interval=0.01)
    )
    assert result["state"] == "applied"
    assert len(factory.transports) == 2
    assert factory.transports[1].packets
    status = service.get_status()
    assert status["device"]["product_name"] == "Katana 15 B12VGK"
    # Resume re-probe registered the new node and re-applied restore state.
    assert service.get_state("lighting")["known"] is True
    assert (
        healthy_root / "sys/devices/platform/msi-ec/shift_mode"
    ).read_text().strip() == "sport"
    snapshot_nodes = [device.node for device in service._snapshot.hidraw_devices]
    assert "/dev/hidraw1" in snapshot_nodes
    assert any(name == "DeviceChanged" for name, _ in signals)


def test_resume_without_restore_config_still_rescans_and_reports_idle(
    healthy_root: Path,
) -> None:
    service, _auth, signals = _service(healthy_root, [TrivialModule()])
    write_text(healthy_root, "/sys/class/dmi/id/product_name", "Resumed Katana\n")
    result = asyncio.run(
        service.restore_after_resume(wait_timeout=0.05, retry_interval=0.01)
    )
    assert result["state"] == "idle"
    assert service.get_status()["device"]["product_name"] == "Resumed Katana"
    assert ("DeviceChanged", ()) in signals


def test_daemon_boot_restore_applies_api_state_and_serves_restore_status(
    healthy_root: Path,
    daemon_factory: Any,
    private_bus: str,
) -> None:
    StateStore(HostSystem(root=healthy_root)).set(
        "boot_restore",
        {
            "profile": None,
            "modules": {
                "performance": {"shift_mode": "turbo"},
                "battery": {"charge_limit": 70},
            },
        },
    )
    daemon_factory(healthy_root)
    deadline = time.time() + 5.0
    while time.time() < deadline:
        if (
            healthy_root / "sys/devices/platform/msi-ec/shift_mode"
        ).read_text().strip() == "turbo":
            break
        time.sleep(0.02)
    assert (
        healthy_root / "sys/devices/platform/msi-ec/shift_mode"
    ).read_text().strip() == "turbo"
    assert (
        healthy_root / "sys/class/power_supply/BAT1/charge_control_end_threshold"
    ).read_text().strip() == "70"

    async def scenario() -> dict[str, Any]:
        client = await DaemonClient.connect(private_bus)
        try:
            deadline = asyncio.get_running_loop().time() + 3.0
            while True:
                status = await client.get_restore_status()
                if status["state"] == "applied" or asyncio.get_running_loop().time() > deadline:
                    return status
                await asyncio.sleep(0.02)
        finally:
            await client.close()

    status = asyncio.run(scenario())
    assert status["state"] == "applied"
    assert status["pending"] == []


def test_daemon_serves_bus_while_boot_restore_waits_for_missing_device(
    reference_root: Path,
    daemon_factory: Any,
    private_bus: str,
) -> None:
    StateStore(HostSystem(root=reference_root)).set(
        "boot_restore",
        {
            "profile": None,
            "modules": {"performance": {"shift_mode": "eco"}},
        },
    )
    started = time.monotonic()
    daemon_factory(reference_root, timeout=4.0)
    assert time.monotonic() - started < 4.0

    async def scenario() -> dict[str, Any]:
        client = await DaemonClient.connect(private_bus)
        try:
            return await client.get_info()
        finally:
            await client.close()

    info = asyncio.run(scenario())
    assert info["board_name"] == "MS-1585"
