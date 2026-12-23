from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from dbus_fast import Message, MessageType
from msi_test_helpers import write_text
from msi_trivial_module import RecordingAuthorizer

from msi_center.backends.host import HostSystem
from msi_center.backends.power_supply import read_ac_online
from msi_center.core.errors import ValidationError
from msi_center.core.modules import ModuleRegistry
from msi_center.core.service import DaemonService
from msi_center.core.snapshot import collect_snapshot, collect_telemetry
from msi_center.core.stores import AutomationStore
from msi_center.daemon.events import PowerProfilesWatcher
from msi_center.modules.battery import BatteryModule
from msi_center.modules.performance import PerformanceModule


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


def _set_ac(root: Path, online: int) -> None:
    write_text(root, "/sys/class/power_supply/ADP1/type", "Mains\n")
    write_text(root, "/sys/class/power_supply/ADP1/online", f"{online}\n")


def test_read_ac_online_from_reference_healthy_and_missing_adapters(
    reference_root: Path, healthy_root: Path, tmp_path: Path
) -> None:
    assert read_ac_online(HostSystem(root=reference_root)) is True

    battery_only = tmp_path / "battery-only"
    write_text(battery_only, "/sys/class/power_supply/BAT1/type", "Battery\n")
    write_text(battery_only, "/sys/class/power_supply/BAT1/online", "1\n")
    assert read_ac_online(HostSystem(root=battery_only)) is None

    _set_ac(tmp_path, 0)
    assert read_ac_online(HostSystem(root=tmp_path)) is False

    write_text(tmp_path, "/sys/class/power_supply/AC/type", "Mains\n")
    write_text(tmp_path, "/sys/class/power_supply/AC/online", "0\n")
    write_text(tmp_path, "/sys/class/power_supply/ADP1/online", "1\n")
    assert read_ac_online(HostSystem(root=tmp_path)) is True

    write_text(tmp_path, "/sys/class/power_supply/ADP1/online", "garbage\n")
    write_text(tmp_path, "/sys/class/power_supply/AC/online", "0\n")
    assert read_ac_online(HostSystem(root=tmp_path)) is False


def test_snapshot_and_telemetry_include_ac_online(healthy_root: Path) -> None:
    host = HostSystem(root=healthy_root)
    snapshot = collect_snapshot(host)
    assert snapshot.ac_online is True
    _set_ac(healthy_root, 0)
    refreshed = collect_telemetry(host, snapshot)
    assert refreshed.ac_online is False
    assert snapshot.ac_online is True


def test_automation_store_nested_ppd_rule_roundtrip_and_validation(tmp_path: Path) -> None:
    store = AutomationStore(HostSystem(root=tmp_path))
    rules = {
        "on_ac": "balanced",
        "on_battery": "low",
        "on_ppd_profile": {"power-saver": "low", "performance": "max"},
    }
    store.save(rules)
    assert store.load() == rules
    assert AutomationStore(HostSystem(root=tmp_path)).load() == rules

    for bad in (
        {"on_ppd_profile": "low"},
        {"on_ppd_profile": {"unknown": "low"}},
        {"on_ppd_profile": {"balanced": "Quiet!"}},
        {"on_ac": "quiet\n"},
    ):
        with pytest.raises(ValidationError):
            store.save(bad)

    write_text(
        tmp_path,
        "/var/lib/msi-center/automation.toml",
        "[on_ppd_profile]\nbalanced = 5\n",
    )
    with pytest.raises(ValidationError):
        store.load()


def test_auto_switch_applies_on_ac_and_battery_triggers(
    healthy_root: Path,
) -> None:
    signals: list[tuple[str, tuple[Any, ...]]] = []
    service, auth, _ = _service(
        healthy_root,
        [PerformanceModule(), BatteryModule()],
        signals=signals,
    )
    asyncio.run(
        service.save_profile(
            "gaming", {"modules": {"performance": {"shift_mode": "turbo"}}}, ":1.1"
        )
    )
    asyncio.run(
        service.save_profile(
            "low", {"modules": {"performance": {"shift_mode": "eco"}}}, ":1.1"
        )
    )
    asyncio.run(service.set_auto_switch({"on_ac": "gaming", "on_battery": "low"}, ":1.2"))
    auth.calls.clear()
    signals.clear()

    first = asyncio.run(service.evaluate_automation())
    assert first["triggered"] is True
    assert first["rule"] == "on_ac"
    assert first["profile"] == "gaming"
    assert first["result"]["errors"] == []
    assert (
        healthy_root / "sys/devices/platform/msi-ec/shift_mode"
    ).read_text().strip() == "turbo"
    assert ("AutoSwitchTriggered", ("on_ac", "gaming")) in signals
    assert auth.calls == []

    repeat = asyncio.run(service.evaluate_automation())
    assert repeat["triggered"] is False
    assert repeat["reason"] == "already_applied"

    _set_ac(healthy_root, 0)
    service.rescan()
    battery = asyncio.run(service.evaluate_automation())
    assert battery["triggered"] is True
    assert battery["rule"] == "on_battery"
    assert battery["profile"] == "low"
    assert (
        healthy_root / "sys/devices/platform/msi-ec/shift_mode"
    ).read_text().strip() == "eco"
    assert ("AutoSwitchTriggered", ("on_battery", "low")) in signals


def test_manual_profile_apply_overrides_current_trigger_until_trigger_changes(
    healthy_root: Path,
) -> None:
    service, _auth, _ = _service(healthy_root, [PerformanceModule()])
    asyncio.run(
        service.save_profile(
            "gaming", {"modules": {"performance": {"shift_mode": "turbo"}}}, ":1.1"
        )
    )
    asyncio.run(
        service.save_profile(
            "low", {"modules": {"performance": {"shift_mode": "eco"}}}, ":1.1"
        )
    )
    asyncio.run(service.set_auto_switch({"on_ac": "gaming", "on_battery": "low"}, ":1.2"))
    asyncio.run(service.evaluate_automation())
    assert (
        healthy_root / "sys/devices/platform/msi-ec/shift_mode"
    ).read_text().strip() == "turbo"

    manual = asyncio.run(service.apply_profile("low", None, ":1.3"))
    assert manual["errors"] == []
    assert (
        healthy_root / "sys/devices/platform/msi-ec/shift_mode"
    ).read_text().strip() == "eco"

    overridden = asyncio.run(service.evaluate_automation())
    assert overridden["triggered"] is False
    assert overridden["reason"] == "manual_override"
    assert (
        healthy_root / "sys/devices/platform/msi-ec/shift_mode"
    ).read_text().strip() == "eco"

    # Next trigger change clears the manual override and applies the new rule.
    _set_ac(healthy_root, 0)
    service.rescan()
    next_rule = asyncio.run(service.evaluate_automation())
    assert next_rule["triggered"] is True
    assert next_rule["rule"] == "on_battery"
    assert next_rule["profile"] == "low"

    _set_ac(healthy_root, 1)
    service.rescan()
    back_to_ac = asyncio.run(service.evaluate_automation())
    assert back_to_ac["triggered"] is True
    assert back_to_ac["rule"] == "on_ac"
    assert (
        healthy_root / "sys/devices/platform/msi-ec/shift_mode"
    ).read_text().strip() == "turbo"


def test_auto_switch_ppd_rule_takes_precedence_over_ac_rule(
    healthy_root: Path,
) -> None:
    service, _auth, _ = _service(healthy_root, [PerformanceModule()])
    asyncio.run(
        service.save_profile(
            "gaming", {"modules": {"performance": {"shift_mode": "turbo"}}}, ":1.1"
        )
    )
    asyncio.run(
        service.save_profile(
            "low", {"modules": {"performance": {"shift_mode": "eco"}}}, ":1.1"
        )
    )
    asyncio.run(
        service.set_auto_switch(
            {
                "on_ac": "gaming",
                "on_battery": "low",
                "on_ppd_profile": {
                    "power-saver": "low",
                    "performance": "gaming",
                },
            },
            ":1.2",
        )
    )
    service.set_ppd_profile("power-saver")
    result = asyncio.run(service.evaluate_automation())
    assert result["triggered"] is True
    assert result["rule"] == "on_ppd_profile"
    assert result["profile"] == "low"
    assert (
        healthy_root / "sys/devices/platform/msi-ec/shift_mode"
    ).read_text().strip() == "eco"

    service.set_ppd_profile("balanced")  # no PPD rule -> falls back to on_ac
    fallback = asyncio.run(service.evaluate_automation())
    assert fallback["triggered"] is True
    assert fallback["rule"] == "on_ac"
    assert fallback["profile"] == "gaming"
    assert (
        healthy_root / "sys/devices/platform/msi-ec/shift_mode"
    ).read_text().strip() == "turbo"

    service.set_ppd_profile("performance")
    again = asyncio.run(service.evaluate_automation())
    assert again["triggered"] is True
    assert again["rule"] == "on_ppd_profile"
    assert again["profile"] == "gaming"

    failures = asyncio.run(service.evaluate_automation())
    assert failures["triggered"] is False


class _FakeReply:
    def __init__(
        self,
        body: list[Any] | None = None,
        *,
        message_type: MessageType = MessageType.METHOD_RETURN,
        error_name: str | None = None,
    ) -> None:
        self.body = body or []
        self.message_type = message_type
        self.error_name = error_name


class _Variant:
    def __init__(self, value: Any) -> None:
        self.value = value


class _FakeBus:
    def __init__(self, initial_profile: str | None = "balanced") -> None:
        self.calls: list[Message] = []
        self.handlers: list[Any] = []
        self.initial_profile = initial_profile

    async def call(self, msg: Message) -> _FakeReply:
        self.calls.append(msg)
        if msg.member == "GetNameOwner":
            return _FakeReply([":1.42"])
        if msg.member == "Get" and msg.interface == "org.freedesktop.DBus.Properties":
            if self.initial_profile is None:
                return _FakeReply(
                    ["no such property"],
                    message_type=MessageType.ERROR,
                    error_name="org.freedesktop.DBus.Error.InvalidArgs",
                )
            return _FakeReply([_Variant(self.initial_profile)])
        return _FakeReply([])

    def add_message_handler(self, handler: Any) -> None:
        self.handlers.append(handler)


def _props_signal(
    sender: str,
    *,
    interface: str = "net.hadess.PowerProfiles",
    profile: Any = None,
    invalidated: list[str] | None = None,
) -> Message:
    changed = {} if profile is None else {"ActiveProfile": profile}
    return Message(
        message_type=MessageType.SIGNAL,
        sender=sender,
        path="/net/hadess/PowerProfiles",
        interface="org.freedesktop.DBus.Properties",
        member="PropertiesChanged",
        signature="sa{sv}as",
        body=[interface, changed, list(invalidated or [])],
    )


def test_power_profiles_watcher_initial_profile_owner_check_and_spoofing() -> None:
    bus = _FakeBus(initial_profile="balanced")
    events: list[str] = []
    watcher = PowerProfilesWatcher(bus, events.append)  # type: ignore[arg-type]
    assert asyncio.run(watcher.start()) == "balanced"
    assert any(msg.member == "GetNameOwner" for msg in bus.calls)
    match_rules = [msg.body[0] for msg in bus.calls if msg.member == "AddMatch"]
    assert any("PropertiesChanged" in rule for rule in match_rules)
    assert any("NameOwnerChanged" in rule for rule in match_rules)
    get_calls = [msg for msg in bus.calls if msg.member == "Get"]
    assert get_calls and get_calls[0].body == [
        "net.hadess.PowerProfiles",
        "ActiveProfile",
    ]
    handler = bus.handlers[0]

    # Plain strings and Variant-wrapped values both work.
    handler(_props_signal(":1.42", profile=_Variant("performance")))
    handler(_props_signal(":1.42", profile="power-saver"))
    # Spoofed sender, unrelated interface or unrelated property are ignored.
    handler(_props_signal(":1.99", profile="performance"))
    handler(
        _props_signal(
            ":1.42",
            interface="org.freedesktop.UPower",
            profile="performance",
        )
    )
    handler(_props_signal(":1.42", invalidated=["ActiveProfile"]))
    assert events == ["performance", "power-saver"]

    owner_changed = Message(
        message_type=MessageType.SIGNAL,
        sender="org.freedesktop.DBus",
        path="/org/freedesktop/DBus",
        interface="org.freedesktop.DBus",
        member="NameOwnerChanged",
        signature="sss",
        body=["net.hadess.PowerProfiles", ":1.42", ":1.55"],
    )
    handler(owner_changed)
    handler(_props_signal(":1.42", profile="low"))
    handler(_props_signal(":1.55", profile="balanced"))
    assert events == ["performance", "power-saver", "balanced"]


def test_power_profiles_watcher_unavailable_and_late_owner_changes() -> None:
    class _LateBus:
        def __init__(self) -> None:
            self.owner: str | None = None
            self.current_profile: str | None = None
            self.calls: list[Message] = []
            self.handlers: list[Any] = []

        async def call(self, msg: Message) -> _FakeReply:
            self.calls.append(msg)
            if msg.member == "GetNameOwner":
                if self.owner is None:
                    return _FakeReply(
                        ["not found"],
                        message_type=MessageType.ERROR,
                        error_name="org.freedesktop.DBus.Error.NameHasNoOwner",
                    )
                return _FakeReply([self.owner])
            if msg.member == "Get" and msg.interface == "org.freedesktop.DBus.Properties":
                if self.current_profile is None:
                    return _FakeReply(
                        ["no property"],
                        message_type=MessageType.ERROR,
                        error_name="org.freedesktop.DBus.Error.InvalidArgs",
                    )
                return _FakeReply([_Variant(self.current_profile)])
            return _FakeReply([])

        def add_message_handler(self, handler: Any) -> None:
            self.handlers.append(handler)

    import asyncio as _asyncio

    async def scenario() -> None:
        bus = _LateBus()
        events: list[str | None] = []
        watcher = PowerProfilesWatcher(bus, events.append)  # type: ignore[arg-type]
        assert await watcher.start() is None
        match_rules = [msg.body[0] for msg in bus.calls if msg.member == "AddMatch"]
        assert any("NameOwnerChanged" in rule for rule in match_rules)
        assert any("PropertiesChanged" in rule for rule in match_rules)
        assert bus.handlers
        handler = bus.handlers[0]

        def owner_changed(old: str, new: str) -> Message:
            return Message(
                message_type=MessageType.SIGNAL,
                sender="org.freedesktop.DBus",
                path="/org/freedesktop/DBus",
                interface="org.freedesktop.DBus",
                member="NameOwnerChanged",
                signature="sss",
                body=["net.hadess.PowerProfiles", old, new],
            )

        bus.owner = ":1.55"
        bus.current_profile = "performance"
        handler(owner_changed("", ":1.55"))
        await _asyncio.sleep(0.02)
        assert events[-1] == "performance"

        bus.owner = None
        handler(owner_changed(":1.55", ""))
        assert events[-1] is None

        bus.owner = ":1.77"
        bus.current_profile = "power-saver"
        handler(owner_changed("", ":1.77"))
        await _asyncio.sleep(0.02)
        assert events[-1] == "power-saver"

    _asyncio.run(scenario())


def test_read_ac_online_falls_back_to_battery_status_when_no_adapter(
    tmp_path: Path,
) -> None:
    write_text(tmp_path, "/sys/class/power_supply/BAT1/type", "Battery\n")
    write_text(tmp_path, "/sys/class/power_supply/BAT1/status", "Discharging\n")
    assert read_ac_online(HostSystem(root=tmp_path)) is False
    write_text(tmp_path, "/sys/class/power_supply/BAT1/status", "Charging\n")
    assert read_ac_online(HostSystem(root=tmp_path)) is True
    write_text(tmp_path, "/sys/class/power_supply/BAT1/status", "Full\n")
    assert read_ac_online(HostSystem(root=tmp_path)) is True
    write_text(tmp_path, "/sys/class/power_supply/BAT1/status", "Unknown\n")
    assert read_ac_online(HostSystem(root=tmp_path)) is None


def test_manual_override_is_configurable_via_admin_config(
    healthy_root: Path,
) -> None:
    from msi_center.core.config import DaemonConfig, load_config
    from msi_center.core.errors import ConfigError

    host = HostSystem(root=healthy_root)
    assert load_config(host).manual_override is True
    write_text(
        healthy_root,
        "/etc/msi-center/config.toml",
        "[automation]\nmanual_override = false\n",
    )
    assert load_config(host).manual_override is False
    write_text(
        healthy_root,
        "/etc/msi-center/config.toml",
        '[automation]\nmanual_override = "no"\n',
    )
    with pytest.raises(ConfigError):
        load_config(host)
    write_text(
        healthy_root,
        "/etc/msi-center/config.toml",
        "[automation]\nunknown = 1\n",
    )
    with pytest.raises(ConfigError):
        load_config(host)

    write_text(
        healthy_root,
        "/etc/msi-center/config.toml",
        "[automation]\nmanual_override = false\n",
    )
    service = DaemonService(
        host=host,
        registry=ModuleRegistry([PerformanceModule()]),
        authorizer=RecordingAuthorizer(),
        config=DaemonConfig(manual_override=False),
    )
    asyncio.run(
        service.save_profile(
            "gaming", {"modules": {"performance": {"shift_mode": "turbo"}}}, ":1.1"
        )
    )
    asyncio.run(
        service.save_profile(
            "low", {"modules": {"performance": {"shift_mode": "eco"}}}, ":1.1"
        )
    )
    asyncio.run(service.set_auto_switch({"on_ac": "gaming"}, ":1.2"))
    asyncio.run(service.evaluate_automation())
    asyncio.run(service.apply_profile("low", None, ":1.3"))
    reapply = asyncio.run(service.evaluate_automation())
    assert reapply["triggered"] is True
    assert (
        healthy_root / "sys/devices/platform/msi-ec/shift_mode"
    ).read_text().strip() == "turbo"


def test_rescan_coordinator_and_telemetry_poller_run_post_snapshot_hooks() -> None:
    from msi_center.daemon.rescan import RescanCoordinator
    from msi_center.daemon.telemetry import TelemetryPoller

    class FakeRescanService:
        def __init__(self) -> None:
            self.calls = 0
            self.post_calls = 0

        def collect_snapshot_data(self) -> str:
            return f"snap-{self.calls}"

        def apply_snapshot(self, snapshot: str) -> dict[str, Any]:
            self.calls += 1
            return {"changed": self.calls == 1, "modules": {}}

        async def process_post_snapshot(self) -> None:
            self.post_calls += 1

    async def rescan_scenario() -> None:
        service = FakeRescanService()
        coordinator = RescanCoordinator(service, min_interval=0.0)  # type: ignore[arg-type]
        await coordinator.request()
        assert service.post_calls == 1
        await coordinator.request()
        assert service.post_calls == 1
        await coordinator.close()

    asyncio.run(rescan_scenario())

    class FakeTelemetryService:
        def __init__(self) -> None:
            self.runs = 0
            self.post_calls = 0

        def collect_telemetry_data(self) -> tuple[int, int]:
            return self.runs, 0

        def apply_telemetry(self, snapshot: Any, generation: int | None = None) -> dict[str, Any]:
            self.runs += 1
            return {"changed": self.runs == 1}

        async def process_post_snapshot(self) -> None:
            self.post_calls += 1

    async def telemetry_scenario() -> None:
        service = FakeTelemetryService()
        poller = TelemetryPoller(service, interval=0.01)  # type: ignore[arg-type]
        await poller._poll_once()
        assert service.post_calls == 1
        await poller._poll_once()
        assert service.post_calls == 1

    asyncio.run(telemetry_scenario())


def test_dbus_nested_automation_rules_and_profile_import_export(
    private_bus: str,
    healthy_root: Path,
    daemon_thread_factory,
) -> None:
    from msi_center.clients.dbus_client import DaemonClient
    from msi_center.modules.battery import BatteryModule

    daemon_thread_factory(
        healthy_root, modules=[PerformanceModule(), BatteryModule()]
    )

    async def scenario() -> None:
        client = await DaemonClient.connect(private_bus)
        try:
            saved = await client.save_profile(
                "gaming", {"modules": {"performance": {"shift_mode": "turbo"}}}
            )
            assert saved["schema_version"] == 1
            exported = await client.export_profile("gaming")
            assert exported["schema_version"] == 1
            imported = await client.import_profile("copy", exported["toml"])
            assert imported["name"] == "copy"
            assert imported["modules"] == saved["modules"]

            rules = await client.set_auto_switch(
                {
                    "on_ac": "gaming",
                    "on_battery": "balanced",
                    "on_ppd_profile": {"power-saver": "balanced"},
                }
            )
            assert rules["on_ppd_profile"] == {"power-saver": "balanced"}
            assert await client.get_auto_switch() == rules
            status = await client.get_restore_status()
            assert status["state"] == "idle"
        finally:
            await client.close()

    asyncio.run(scenario())


def test_daemon_ac_unplug_replug_triggers_configured_profiles(
    healthy_root: Path,
    daemon_factory,
    private_bus: str,
) -> None:
    import time

    from msi_center.clients.dbus_client import DaemonClient
    from msi_center.core.stores import AutomationStore, ProfileStore

    host = HostSystem(root=healthy_root)
    store = ProfileStore(host)
    store.save_profile(
        "gaming", {"modules": {"performance": {"shift_mode": "turbo"}}}
    )
    store.save_profile("low", {"modules": {"performance": {"shift_mode": "eco"}}})
    AutomationStore(host).save({"on_ac": "gaming", "on_battery": "low"})
    shift_path = healthy_root / "sys/devices/platform/msi-ec/shift_mode"

    daemon_factory(healthy_root)

    def wait_for(value: str, timeout: float = 10.0) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if shift_path.read_text().strip() == value:
                return
            time.sleep(0.05)
        raise AssertionError(f"shift_mode did not become {value!r}; got {shift_path.read_text()!r}")

    wait_for("turbo")
    _set_ac(healthy_root, 0)
    wait_for("eco")
    _set_ac(healthy_root, 1)
    wait_for("turbo")

    async def status() -> dict[str, Any]:
        client = await DaemonClient.connect(private_bus)
        try:
            return await client.get_state("performance")
        finally:
            await client.close()

    assert asyncio.run(status())["settings"]["shift_mode"] == "turbo"


def test_ac_change_during_profile_apply_is_not_lost(healthy_root: Path) -> None:
    from msi_center.daemon.telemetry import TelemetryPoller

    replug: list[bool] = []

    class ReplugDuringApply(PerformanceModule):
        def apply(self, patch: Any, options: Any) -> Any:
            result = super().apply(patch, options)
            if replug:
                replug.clear()
                _set_ac(healthy_root, 1)
            return result

    shift_path = healthy_root / "sys/devices/platform/msi-ec/shift_mode"
    service, _auth, _ = _service(healthy_root, [ReplugDuringApply()])

    async def scenario() -> None:
        for name, mode in (("gaming", "turbo"), ("low", "eco")):
            await service.save_profile(
                name, {"modules": {"performance": {"shift_mode": mode}}}, ":1.1"
            )
        await service.set_auto_switch({"on_ac": "gaming", "on_battery": "low"}, ":1.2")
        await service.evaluate_automation()
        poller = TelemetryPoller(service)
        _set_ac(healthy_root, 0)
        replug.append(True)
        await poller._poll_once()
        assert shift_path.read_text().strip() == "eco"
        await poller._poll_once()
        assert shift_path.read_text().strip() == "turbo"

    asyncio.run(scenario())
