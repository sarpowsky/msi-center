from __future__ import annotations

import asyncio
import json
import tomllib
from pathlib import Path
from typing import Any

import pytest
from msi_trivial_module import RecordingAuthorizer, TrivialModule

from msi_center.backends.host import HostSystem
from msi_center.core.errors import BackendError, NotAuthorizedError, ValidationError
from msi_center.core.modules import ApplyResult, ModuleRegistry
from msi_center.core.service import DaemonService
from msi_center.core.stores import ProfileStore, validate_profile_data
from msi_center.modules.battery import BatteryModule
from msi_center.modules.lighting import LightingModule
from msi_center.modules.performance import PerformanceModule


class FakeTransport:
    def __init__(self, fail: bool = False) -> None:
        self.packets: list[bytes] = []
        self.closed = False
        self.fail = fail

    def send_feature_report(self, data: bytes) -> int:
        if self.fail:
            raise BackendError("HID write failed")
        self.packets.append(bytes(data))
        return len(data)

    def close(self) -> None:
        self.closed = True


def _service(
    root: Path,
    modules: list[Any],
    auth: RecordingAuthorizer | None = None,
    signals: list[tuple[str, tuple[Any, ...]]] | None = None,
) -> tuple[DaemonService, RecordingAuthorizer, list[tuple[str, tuple[Any, ...]]]]:
    recorded = signals if signals is not None else []
    authorizer = auth or RecordingAuthorizer()
    return (
        DaemonService(
            host=HostSystem(root=root),
            registry=ModuleRegistry(modules),
            authorizer=authorizer,
            signal_sink=lambda name, args: recorded.append((name, args)),
        ),
        authorizer,
        recorded,
    )


def test_profile_payloads_expose_schema_version_and_accept_v1_only(tmp_path: Path) -> None:
    store = ProfileStore(HostSystem(root=tmp_path))
    for profile in store.list_profiles():
        assert profile["schema_version"] == 1
    assert store.get_profile("quiet")["schema_version"] == 1

    saved = store.save_profile(
        "gaming", {"schema_version": 1, "modules": {"dummy": {"value": 4}}}
    )
    assert saved["schema_version"] == 1
    assert saved["modules"] == {"dummy": {"value": 4}}
    assert store.get_profile("gaming")["schema_version"] == 1

    with pytest.raises(ValidationError):
        validate_profile_data({"schema_version": 2, "modules": {}})
    with pytest.raises(ValidationError):
        store.save_profile("badversion", {"schema_version": 2, "modules": {}})
    with pytest.raises(ValidationError):
        store.save_profile("badschema", {"schema_version": "1", "modules": {}})


def test_profile_store_export_import_toml_roundtrip(tmp_path: Path) -> None:
    store = ProfileStore(HostSystem(root=tmp_path))
    store.save_profile(
        "gaming",
        {
            "modules": {
                "performance": {"shift_mode": "turbo", "cooler_boost": True},
                "lighting": {
                    "effect": "wave",
                    "colors": [[255, 0, 0], [0, 0, 255]],
                    "speed": 2.5,
                },
            }
        },
    )
    exported = store.export_profile_toml("gaming")
    parsed = tomllib.loads(exported)
    assert parsed["schema_version"] == 1
    assert parsed["modules"]["performance"] == {
        "shift_mode": "turbo",
        "cooler_boost": True,
    }
    assert parsed["modules"]["lighting"]["colors"] == [[255, 0, 0], [0, 0, 255]]

    store.save_profile(
        "imported",
        {"schema_version": 1, **tomllib.loads(exported)},
    )
    assert store.get_profile("imported")["modules"] == store.get_profile("gaming")[
        "modules"
    ]


def test_service_export_import_profiles_validate_and_gate_experimental(
    reference_root: Path,
) -> None:
    service, auth, _signals = _service(reference_root, [TrivialModule()])
    asyncio.run(
        service.save_profile(
            "gaming", {"schema_version": 1, "modules": {"trivial": {"value": 9}}}, ":1.1"
        )
    )
    exported = service.export_profile("gaming")
    assert exported["name"] == "gaming"
    assert exported["schema_version"] == 1
    parsed = tomllib.loads(exported["toml"])
    assert parsed["schema_version"] == 1
    assert parsed["modules"]["trivial"] == {"value": 9}

    auth.calls.clear()
    imported = asyncio.run(service.import_profile("copy", exported["toml"], ":1.2"))
    assert imported["name"] == "copy"
    assert imported["schema_version"] == 1
    assert imported["modules"] == {"trivial": {"value": 9}}
    assert auth.calls == [("org.msicenter.profiles", ":1.2")]
    assert service.get_profile("copy")["modules"] == {"trivial": {"value": 9}}

    for bad in (
        "schema_version = 2\n[modules.trivial]\nvalue = 1\n",
        "not toml [",
        'schema_version = 1\n[modules.trivial]\nvalue = 1000\n',
    ):
        with pytest.raises(ValidationError):
            asyncio.run(service.import_profile("bad", bad, ":1.3"))
    with pytest.raises(ValidationError):
        service.export_profile("missing")
    with pytest.raises(ValidationError):
        asyncio.run(service.import_profile("quiet", exported["toml"], ":1.3"))
    with pytest.raises(ValidationError):
        asyncio.run(service.import_profile("huge", "x" * (70 * 1024), ":1.3"))

    experimental_toml = (
        "schema_version = 1\n[modules.trivial]\nec_curve = [1, 2]\n"
    )
    denied_service, denied_auth, _ = _service(
        reference_root,
        [TrivialModule()],
        auth=RecordingAuthorizer(denied_actions={"org.msicenter.experimental"}),
    )
    with pytest.raises(NotAuthorizedError):
        asyncio.run(denied_service.import_profile("tuned", experimental_toml, ":1.4"))
    assert denied_auth.calls == [
        ("org.msicenter.profiles", ":1.4"),
        ("org.msicenter.experimental", ":1.4"),
    ]


def test_lighting_profile_section_applies_with_performance_and_battery(
    healthy_root: Path,
) -> None:
    transport = FakeTransport()
    lighting = LightingModule(transport_factory=lambda vid, pid: transport)
    service, auth, signals = _service(
        healthy_root,
        [PerformanceModule(), BatteryModule(), lighting],
    )
    saved = asyncio.run(
        service.save_profile(
            "night",
            {
                "modules": {
                    "lighting": {
                        "effect": "steady",
                        "colors": [[0, 0, 255]],
                        "zone_mask": 15,
                    },
                    "battery": {"charge_limit": 70},
                    "performance": {"shift_mode": "eco"},
                }
            },
            ":1.1",
        )
    )
    assert saved["modules"]["lighting"]["effect"] == "steady"
    auth.calls.clear()
    result = asyncio.run(service.apply_profile("night", None, ":1.2"))
    assert list(result["results"]) == ["performance", "battery", "lighting"]
    assert result["errors"] == []
    assert result["results"]["performance"]["applied"] == {"shift_mode": "eco"}
    assert result["results"]["battery"]["applied"] == {"charge_limit": 70}
    assert result["results"]["lighting"]["verification"] == "write_ack"
    assert transport.packets
    assert (
        healthy_root / "sys/devices/platform/msi-ec/shift_mode"
    ).read_text().strip() == "eco"
    assert (
        healthy_root / "sys/class/power_supply/BAT1/charge_control_end_threshold"
    ).read_text().strip() == "70"
    assert ("ActiveProfileChanged", ("night",)) in signals
    state = json.loads((healthy_root / "var/lib/msi-center/state.json").read_text())
    assert state["modules"]["performance"] == {"shift_mode": "eco"}
    assert state["modules"]["battery"] == {"charge_limit": 70}


def test_apply_profile_continues_after_module_exception_and_never_switches_on_total_failure(
    healthy_root: Path,
) -> None:
    class RaisingModule(TrivialModule):
        name = "lighting"

        def on_profile(self, settings: Any, options: Any) -> ApplyResult:
            raise BackendError("HID device disconnected")

    service, _auth, signals = _service(
        healthy_root,
        [PerformanceModule(), RaisingModule()],
    )
    asyncio.run(
        service.save_profile(
            "partial",
            {
                "modules": {
                    "lighting": {"value": 1},
                    "performance": {"shift_mode": "sport"},
                }
            },
            ":1.1",
        )
    )
    result = asyncio.run(service.apply_profile("partial", None, ":1.2"))
    assert result["results"]["performance"]["applied"] == {"shift_mode": "sport"}
    assert "lighting" not in result["results"]
    assert result["errors"] == ["lighting: HID device disconnected"]
    assert ("ActiveProfileChanged", ("partial",)) in signals

    failing_service, _auth, failing_signals = _service(
        healthy_root, [RaisingModule()]
    )
    asyncio.run(
        failing_service.save_profile(
            "allfail", {"modules": {"lighting": {"value": 1}}}, ":1.3"
        )
    )
    failed = asyncio.run(failing_service.apply_profile("allfail", None, ":1.4"))
    assert failed["errors"] == ["lighting: HID device disconnected"]
    assert not any(name == "ActiveProfileChanged" for name, _ in failing_signals)
    state = json.loads((healthy_root / "var/lib/msi-center/state.json").read_text())
    assert state.get("active_profile") != "allfail"


def test_apply_profile_skips_invalid_settings_with_warning_without_side_effects(
    healthy_root: Path,
) -> None:
    service, auth, _ = _service(healthy_root, [PerformanceModule()])
    ProfileStore(HostSystem(root=healthy_root)).save_profile(
        "stale", {"modules": {"performance": {"shift_mode": "bogus"}}}
    )
    result = asyncio.run(service.apply_profile("stale", None, ":1.1"))
    assert result["results"] == {}
    assert result["errors"] == []
    assert any("invalid" in warning for warning in result["warnings"])
    assert (
        healthy_root / "sys/devices/platform/msi-ec/shift_mode"
    ).read_text().strip() == "comfort"


def test_profile_save_accepts_optional_explicit_schema_version(
    healthy_root: Path,
) -> None:
    service, _auth, _ = _service(healthy_root, [PerformanceModule()])
    saved = asyncio.run(
        service.save_profile(
            "v1",
            {"schema_version": 1, "modules": {"performance": {"shift_mode": "sport"}}},
            ":1.1",
        )
    )
    assert saved["schema_version"] == 1
    with pytest.raises(ValidationError):
        asyncio.run(
            service.save_profile(
                "v2",
                {"schema_version": 2, "modules": {}},
                ":1.2",
            )
        )
    # No stray file was created for the rejected profile.
    assert not (
        healthy_root / "var/lib/msi-center/profiles/v2.toml"
    ).exists()


def test_state_store_not_written_for_temporary_profile_lighting_only(
    healthy_root: Path,
) -> None:
    transport = FakeTransport()
    lighting = LightingModule(transport_factory=lambda vid, pid: transport)
    service, _auth, _signals = _service(healthy_root, [lighting])
    asyncio.run(
        service.save_profile(
            "lights",
            {"modules": {"lighting": {"effect": "off"}}},
            ":1.1",
        )
    )
    asyncio.run(service.apply_profile("lights", None, ":1.2"))
    state_path = healthy_root / "var/lib/msi-center/state.json"
    state = json.loads(state_path.read_text())
    assert "lighting" not in state.get("modules", {})
