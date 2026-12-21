from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from msi_test_helpers import add_dmi, add_hidraw
from msi_trivial_module import RecordingAuthorizer

from msi_center.backends.host import HostSystem
from msi_center.core.errors import BackendError, ValidationError
from msi_center.core.modules import (
    ApplyOptions,
    DeviceContext,
    ModuleRegistry,
    ModuleStatus,
)
from msi_center.core.service import DaemonService
from msi_center.core.snapshot import DeviceSnapshot, collect_snapshot
from msi_center.modules.lighting import (
    DEFAULT_SETTINGS,
    LIGHTING_SCHEMA,
    LightingModule,
    protocol,
)


class FakeTransport:
    def __init__(self, *, fail_on_call: int | None = None) -> None:
        self.packets: list[bytes] = []
        self.closed = False
        self.fail_on_call = fail_on_call

    def send_feature_report(self, data: bytes) -> int:
        self.packets.append(bytes(data))
        if self.fail_on_call is not None and len(self.packets) == self.fail_on_call:
            raise OSError("HID write failed")
        return len(data)

    def close(self) -> None:
        self.closed = True


def _module_with_transport(
    transport: FakeTransport,
) -> tuple[LightingModule, list[tuple[int, int]]]:
    opens: list[tuple[int, int]] = []

    def factory(vendor_id: int, product_id: int) -> FakeTransport:
        opens.append((vendor_id, product_id))
        return transport

    return LightingModule(transport_factory=factory), opens


def _probe(module: LightingModule, snapshot: DeviceSnapshot) -> ModuleStatus:
    return module.probe(DeviceContext(snapshot))


def test_probe_available_on_supported_board(healthy_root: Path) -> None:
    module, _ = _module_with_transport(FakeTransport())
    snapshot = collect_snapshot(HostSystem(root=healthy_root))
    status = _probe(module, snapshot)

    assert status.state == "available"
    assert status.reason is None
    assert status.capabilities == {
        "lighting.keyboard_rgb_4zone": {
            "protocol": "msi_4zone_v1",
            "vendor_id": "0x1462",
            "product_id": "0x1601",
            "zones": 4,
            "max_colors": 13,
        }
    }
    assert module.get_state() == {"known": False, "unverified": True, "settings": None}


def test_probe_unavailable_when_controller_or_node_missing(tmp_path: Path) -> None:
    module, _ = _module_with_transport(FakeTransport())
    add_dmi(tmp_path)
    missing_controller = _probe(module, collect_snapshot(HostSystem(root=tmp_path)))
    assert missing_controller.state == "unavailable"
    assert missing_controller.reason == "hid_controller_missing"
    assert missing_controller.capabilities == {}

    add_hidraw(tmp_path, "hidraw0", create_node=False)
    missing_node = _probe(module, collect_snapshot(HostSystem(root=tmp_path)))
    assert missing_node.state == "unavailable"
    assert missing_node.reason == "hid_controller_node_missing"


def test_probe_unavailable_for_unsupported_profile_protocol(healthy_root: Path) -> None:
    module, _ = _module_with_transport(FakeTransport())
    snapshot = collect_snapshot(HostSystem(root=healthy_root))
    assert snapshot.board_profile is not None
    assert snapshot.board_profile.kb_rgb is not None
    other_kb = replace(snapshot.board_profile.kb_rgb, protocol="other_proto")
    other_profile = replace(snapshot.board_profile, kb_rgb=other_kb)
    status = _probe(module, replace(snapshot, board_profile=other_profile))
    assert status.state == "unavailable"
    assert status.reason == "unsupported_protocol:other_proto"


def test_schema_shape_and_validation() -> None:
    payload = LIGHTING_SCHEMA.to_dict()
    by_key = {item["key"]: item for item in payload["settings"]}
    assert list(by_key) == ["effect", "colors", "speed", "direction", "zone_mask"]
    assert by_key["effect"]["choices"] == [
        "steady",
        "breathing",
        "color_cycle",
        "wave",
        "off",
    ]
    assert by_key["direction"]["choices"] == ["left_to_right", "right_to_left"]
    assert by_key["zone_mask"]["min_value"] == 1
    assert by_key["zone_mask"]["max_value"] == 15
    assert by_key["colors"]["kind"] == "color_list"
    assert by_key["colors"]["min_items"] == 1
    assert by_key["colors"]["max_items"] == 13
    assert by_key["speed"]["min_value"] == 0.1
    assert by_key["speed"]["max_value"] == 60.0
    assert all(item["persist"] == "hardware_flash" for item in by_key.values())
    assert LIGHTING_SCHEMA.validate({"effect": "wave", "zone_mask": 5}) == {
        "effect": "wave",
        "zone_mask": 5,
    }

    for bad in (
        {"effect": "turbo"},
        {"effect": 1},
        {"colors": "red"},
        {"colors": []},
        {"colors": [[0, 0, 0]] * 14},
        {"colors": [[1, 2]]},
        {"speed": -1},
        {"speed": 0.05},
        {"speed": 60.1},
        {"speed": True},
        {"speed": float("nan")},
        {"direction": "up"},
        {"zone_mask": 0},
        {"zone_mask": 16},
        {"zone_mask": True},
        {"unknown": 1},
    ):
        with pytest.raises(ValidationError):
            LIGHTING_SCHEMA.validate(bad)


def test_apply_steady_per_zone_matches_old_protocol_sequence() -> None:
    transport = FakeTransport()
    module, opens = _module_with_transport(transport)
    colors = [[255, 0, 0], [0, 255, 0], [0, 0, 255], [255, 255, 0]]
    patch = {"effect": "steady", "zone_mask": 15, "colors": colors}

    result = module.apply(patch, ApplyOptions(save=False))

    expected_packets: list[bytes] = []
    for zone, color in enumerate(colors):
        expected_packets.append(protocol.build_select_zones_packet(1 << zone))
        expected_packets.append(
            protocol.build_set_effect_packet("steady", [color], 3.0, "left_to_right")
        )
    assert transport.packets == expected_packets
    assert opens == [(0x1462, 0x1601)]
    assert transport.closed is True

    expected_applied = {
        "effect": "steady",
        "colors": colors,
        "speed": 3.0,
        "direction": "left_to_right",
        "zone_mask": 15,
    }
    assert result.module == "lighting"
    assert result.requested == patch
    assert result.applied == expected_applied
    assert result.read_back is None
    assert result.verification == "write_ack"
    assert result.warnings == ()
    assert result.errors == ()
    assert module.get_state() == {
        "known": True,
        "unverified": True,
        "settings": expected_applied,
    }


def test_apply_steady_broadcasts_single_color_over_zone_mask() -> None:
    transport = FakeTransport()
    module, _ = _module_with_transport(transport)
    result = module.apply(
        {"effect": "steady", "zone_mask": 0b0101, "colors": [[10, 20, 30]]},
        ApplyOptions(),
    )
    expected = [
        protocol.build_select_zones_packet(0b0001),
        protocol.build_set_effect_packet("steady", [(10, 20, 30)], 3.0, "left_to_right"),
        protocol.build_select_zones_packet(0b0100),
        protocol.build_set_effect_packet("steady", [(10, 20, 30)], 3.0, "left_to_right"),
    ]
    assert transport.packets == expected
    assert result.applied["zone_mask"] == 5
    assert result.applied["colors"] == [[10, 20, 30]]


def test_apply_steady_wrong_color_count_raises_without_sending() -> None:
    transport = FakeTransport()
    module, opens = _module_with_transport(transport)
    with pytest.raises(ValidationError, match="steady"):
        module.apply(
            {"effect": "steady", "zone_mask": 15, "colors": [[255, 0, 0], [0, 0, 0]]},
            ApplyOptions(),
        )
    assert transport.packets == []
    assert opens == []
    assert module.get_state()["known"] is False


def test_apply_animated_wave_with_save_to_flash() -> None:
    transport = FakeTransport()
    module, _ = _module_with_transport(transport)
    patch = {
        "effect": "wave",
        "colors": [[255, 0, 0], [0, 0, 255]],
        "speed": 4.0,
        "direction": "right_to_left",
        "zone_mask": 5,
    }
    result = module.apply(patch, ApplyOptions(save=True))

    assert transport.packets == [
        protocol.build_select_zones_packet(5),
        protocol.build_set_effect_packet(
            "wave", [(255, 0, 0), (0, 0, 255)], 4.0, "right_to_left"
        ),
        protocol.build_save_flash_packet(),
    ]
    assert result.applied == patch
    assert result.verification == "write_ack"
    assert module.get_state()["settings"] == patch


def test_apply_off_and_partial_patch_merging() -> None:
    transport = FakeTransport()
    module, _ = _module_with_transport(transport)
    module.apply({"effect": "off"}, ApplyOptions())
    assert transport.packets == [
        protocol.build_select_zones_packet(15),
        protocol.build_set_effect_packet("off", [(0, 0, 0)], 3.0, "left_to_right"),
    ]
    assert module.get_state()["settings"]["effect"] == "off"
    assert module.get_state()["settings"]["zone_mask"] == 15

    transport2 = FakeTransport()
    module2, _ = _module_with_transport(transport2)
    module2.apply(
        {
            "effect": "wave",
            "colors": [[1, 2, 3]],
            "speed": 4.0,
            "direction": "right_to_left",
            "zone_mask": 5,
        },
        ApplyOptions(),
    )
    transport2.packets.clear()
    result = module2.apply({"effect": "steady", "colors": [[9, 8, 7]]}, ApplyOptions())
    assert transport2.packets == [
        protocol.build_select_zones_packet(1),
        protocol.build_set_effect_packet("steady", [(9, 8, 7)], 3.0, "left_to_right"),
        protocol.build_select_zones_packet(4),
        protocol.build_set_effect_packet("steady", [(9, 8, 7)], 3.0, "left_to_right"),
    ]
    assert result.applied["speed"] == 4.0
    assert result.applied["direction"] == "right_to_left"
    assert result.applied["zone_mask"] == 5
    assert result.applied["colors"] == [[9, 8, 7]]


@pytest.mark.parametrize(
    "patch",
    [
        {"effect": "breathing", "colors": [(0, 0, 0)] * 14},
        {"effect": "breathing", "colors": "red"},
        {"effect": "breathing", "colors": [[1, 2]]},
        {"effect": "breathing", "colors": [[1, 2, 300]]},
        {"effect": "breathing", "speed": 0.05},
        {"effect": "breathing", "speed": 61.0},
        {"effect": "wave", "zone_mask": 0},
        {"effect": "wave", "zone_mask": 16},
        {"effect": "wave", "direction": "left"},
        {"effect": "disco"},
    ],
)
def test_apply_rejects_semantic_invalid_patch_without_opening_device(
    patch: dict[str, Any]
) -> None:
    transport = FakeTransport()
    module, opens = _module_with_transport(transport)
    with pytest.raises(ValidationError):
        module.apply(patch, ApplyOptions())
    assert transport.packets == []
    assert opens == []


def test_apply_transport_error_raises_backend_error_and_keeps_state_unknown() -> None:
    transport = FakeTransport(fail_on_call=2)
    module, _ = _module_with_transport(transport)
    with pytest.raises(BackendError, match="lighting"):
        module.apply(
            {
                "effect": "steady",
                "zone_mask": 3,
                "colors": [[255, 0, 0], [0, 255, 0]],
            },
            ApplyOptions(),
        )
    assert transport.closed is True
    assert module.get_state() == {"known": False, "unverified": True, "settings": None}


def test_export_profile_and_on_profile() -> None:
    transport = FakeTransport()
    module, _ = _module_with_transport(transport)
    assert module.export_profile() == {}
    module.apply({"effect": "off"}, ApplyOptions())
    assert module.export_profile() == module.get_state()["settings"]
    result = module.on_profile(
        {"effect": "steady", "colors": [[1, 2, 3]], "zone_mask": 1},
        ApplyOptions(),
    )
    assert result.module == "lighting"
    assert result.applied["effect"] == "steady"
    assert module.get_state()["settings"]["colors"] == [[1, 2, 3]]


def test_daemon_service_integration_persists_unverified_state(reference_root: Path) -> None:
    transport = FakeTransport()
    module, _ = _module_with_transport(transport)
    service = DaemonService(
        host=HostSystem(root=reference_root),
        registry=ModuleRegistry([module]),
        authorizer=RecordingAuthorizer(),
    )
    modules = service.list_modules()
    assert modules[0]["id"] == "lighting"
    assert modules[0]["status"] == "available"
    assert "lighting.keyboard_rgb_4zone" in modules[0]["capabilities"]

    result = asyncio.run(
        service.apply(
            "lighting",
            {"effect": "steady", "colors": [[255, 0, 0]], "zone_mask": 15},
            {"save": False},
            ":1.5",
        )
    )
    assert result["applied"]["effect"] == "steady"
    assert result["verification"] == "write_ack"
    assert result["read_back"] is None
    state = service.get_state("lighting")
    assert state["known"] is True
    assert state["unverified"] is True
    assert state["settings"]["colors"] == [[255, 0, 0]]
    # Lighting persists in hardware flash only; temporary applies are not
    # duplicated into daemon state.json.
    state_file = reference_root / "var/lib/msi-center/state.json"
    assert not state_file.exists()


def test_probe_checks_hidapi_dependency_for_default_transport(
    healthy_root: Path, monkeypatch
) -> None:
    import msi_center.modules.lighting.module as lighting_module

    monkeypatch.setattr(lighting_module.importlib.util, "find_spec", lambda name: None)
    module = LightingModule()
    status = _probe(module, collect_snapshot(HostSystem(root=healthy_root)))
    assert status.state == "unavailable"
    assert status.reason == "dependency_missing:hidapi"

    injected, _ = _module_with_transport(FakeTransport())
    injected_status = _probe(injected, collect_snapshot(HostSystem(root=healthy_root)))
    assert injected_status.state == "available"


def test_probe_accepts_valid_interface_when_sibling_node_is_missing(tmp_path: Path) -> None:
    add_dmi(tmp_path)
    add_hidraw(tmp_path, "hidraw0", create_node=False)
    add_hidraw(tmp_path, "hidraw1", create_node=True)
    module, _ = _module_with_transport(FakeTransport())
    status = _probe(module, collect_snapshot(HostSystem(root=tmp_path)))
    assert status.state == "available"


def test_probe_unavailable_resets_cached_state_and_partial_write_clears_known(
    healthy_root: Path,
) -> None:
    transport = FakeTransport()
    module, _ = _module_with_transport(transport)
    snapshot = collect_snapshot(HostSystem(root=healthy_root))
    assert _probe(module, snapshot).state == "available"
    module.apply({"effect": "off"}, ApplyOptions())
    assert module.get_state()["known"] is True

    # A failure after at least one packet makes the cached state unknown.
    transport.fail_on_call = len(transport.packets) + 2
    with pytest.raises(BackendError):
        module.apply({"effect": "off"}, ApplyOptions())
    assert module.get_state() == {"known": False, "unverified": True, "settings": None}

    # Re-establish known state, then remove the controller; probe resets it.
    transport.fail_on_call = None
    module.apply({"effect": "off"}, ApplyOptions())
    assert module.get_state()["known"] is True
    (healthy_root / "sys/class/hidraw/hidraw0/device/uevent").unlink()
    (healthy_root / "dev/hidraw0").unlink()
    missing = _probe(module, collect_snapshot(HostSystem(root=healthy_root)))
    assert missing.state == "unavailable"
    assert module.get_state() == {"known": False, "unverified": True, "settings": None}


def test_invalid_lighting_bounds_rejected_before_polkit_in_profile_and_restore(
    reference_root: Path,
) -> None:
    transport = FakeTransport()
    module, _ = _module_with_transport(transport)
    auth = RecordingAuthorizer()
    service = DaemonService(
        host=HostSystem(root=reference_root),
        registry=ModuleRegistry([module]),
        authorizer=auth,
    )
    with pytest.raises(ValidationError):
        asyncio.run(
            service.save_profile(
                "bad-colors",
                {"modules": {"lighting": {"colors": [[0, 0, 0]] * 14}}},
                ":1.1",
            )
        )
    with pytest.raises(ValidationError):
        asyncio.run(
            service.set_boot_restore(
                {"profile": None, "modules": {"lighting": {"speed": 1000}}},
                ":1.1",
            )
        )
    assert auth.calls == []


def test_builtin_modules_contains_all_release_modules() -> None:
    from msi_center.modules import builtin_modules

    modules = builtin_modules()
    assert [module.name for module in modules] == [
        "lighting",
        "performance",
        "battery",
        "system_controls",
        "fan_thermal",
        "system",
    ]
    assert isinstance(modules[0], LightingModule)
    assert modules[0].provides_ui is True
    assert DEFAULT_SETTINGS["effect"] == "steady"
