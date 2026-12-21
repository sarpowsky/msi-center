from __future__ import annotations

import json
from pathlib import Path

from msi_center.clients.cli import main
from msi_center.clients.lighting_cli import parse_hex_color, parse_zone_mask
from msi_center.core.errors import ValidationError
from msi_center.modules.lighting import LightingModule, protocol


class FakeTransport:
    def __init__(self) -> None:
        self.packets: list[bytes] = []
        self.closed = False

    def send_feature_report(self, data: bytes) -> int:
        self.packets.append(bytes(data))
        return len(data)

    def close(self) -> None:
        self.closed = True


def _run(monkeypatch, capsys, private_bus: str, argv: list[str]) -> tuple[int, str, str]:
    monkeypatch.setenv("MSI_CENTER_BUS_ADDRESS", private_bus)
    code = main(argv)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_parse_color_and_zone_helpers() -> None:
    assert parse_hex_color("#ff0080") == [255, 0, 128]
    assert parse_hex_color("00FF10") == [0, 255, 16]
    for bad in ("zzzzzz", "#fff", "ff00", "", "#ff00gg"):
        try:
            parse_hex_color(bad)
        except ValidationError:
            pass
        else:
            raise AssertionError(f"color should be rejected: {bad!r}")

    assert parse_zone_mask("1") == 0b0001
    assert parse_zone_mask("1,3") == 0b0101
    assert parse_zone_mask("1,2,3,4") == 0b1111
    assert parse_zone_mask("all") == 0b1111
    for bad in ("", "0", "5", "1,,2", "a", "1-4", "1,1?"):
        try:
            parse_zone_mask(bad)
        except ValidationError:
            pass
        else:
            raise AssertionError(f"zone mask should be rejected: {bad!r}")


def test_lighting_get_unknown_presets_and_json(
    monkeypatch, capsys, private_bus: str, reference_root: Path, daemon_thread_factory
) -> None:
    transport = FakeTransport()
    module = LightingModule(transport_factory=lambda vid, pid: transport)
    daemon_thread_factory(reference_root, modules=[module])

    code, out, err = _run(monkeypatch, capsys, private_bus, ["lighting", "get", "--json"])
    assert code == 0
    assert err == ""
    assert json.loads(out) == {"known": False, "unverified": True, "settings": None}

    code, out, err = _run(monkeypatch, capsys, private_bus, ["lighting", "get"])
    assert code == 0
    assert "unknown" in out.lower()

    code, out, _ = _run(monkeypatch, capsys, private_bus, ["lighting", "presets"])
    assert code == 0
    assert "all-red: #ff0000" in out
    assert "all-green: #00ff00" in out
    assert "all-blue: #0000ff" in out
    assert "all-white: #ffffff" in out
    assert "rainbow: #ff0000, #ffa500, #00ff00, #0000ff" in out

    code, out, _ = _run(
        monkeypatch, capsys, private_bus, ["lighting", "presets", "--json"]
    )
    assert code == 0
    presets = json.loads(out)
    assert presets["all-red"] == {"effect": "steady", "colors": [[255, 0, 0]]}
    assert presets["rainbow"]["effect"] == "steady"
    assert presets["rainbow"]["zone_mask"] == 15


def test_lighting_set_wave_and_get_state(
    monkeypatch, capsys, private_bus: str, reference_root: Path, daemon_thread_factory
) -> None:
    transport = FakeTransport()
    module = LightingModule(transport_factory=lambda vid, pid: transport)
    daemon_thread_factory(reference_root, modules=[module])

    code, out, err = _run(
        monkeypatch,
        capsys,
        private_bus,
        [
            "lighting",
            "set",
            "--effect",
            "wave",
            "--colors",
            "#ff0000",
            "0000ff",
            "--speed",
            "4.5",
            "--direction",
            "right_to_left",
            "--zones",
            "all",
        ],
    )
    assert code == 0
    assert err == ""
    assert "Applied lighting settings" in out
    assert "known: yes" in out
    assert transport.packets == [
        protocol.build_select_zones_packet(15),
        protocol.build_set_effect_packet(
            "wave", [(255, 0, 0), (0, 0, 255)], 4.5, "right_to_left"
        ),
    ]

    code, out, _ = _run(monkeypatch, capsys, private_bus, ["lighting", "get", "--json"])
    assert code == 0
    assert json.loads(out) == {
        "known": True,
        "unverified": True,
        "settings": {
            "effect": "wave",
            "colors": [[255, 0, 0], [0, 0, 255]],
            "speed": 4.5,
            "direction": "right_to_left",
            "zone_mask": 15,
        },
    }

    transport.packets.clear()
    code, out, _ = _run(
        monkeypatch,
        capsys,
        private_bus,
        [
            "lighting",
            "set",
            "--effect",
            "steady",
            "--colors",
            "ff0000",
            "00ff00",
            "--zones",
            "1,2",
            "--save",
            "--json",
        ],
    )
    assert code == 0
    payload = json.loads(out)
    assert payload["result"]["applied"]["zone_mask"] == 3
    assert payload["result"]["applied"]["speed"] == 4.5
    assert payload["state"]["settings"]["colors"] == [[255, 0, 0], [0, 255, 0]]
    assert transport.packets == [
        protocol.build_select_zones_packet(0b0001),
        protocol.build_set_effect_packet("steady", [(255, 0, 0)], 3.0, "left_to_right"),
        protocol.build_select_zones_packet(0b0010),
        protocol.build_set_effect_packet("steady", [(0, 255, 0)], 3.0, "left_to_right"),
        protocol.build_save_flash_packet(),
    ]


def test_lighting_set_preset_and_off(
    monkeypatch, capsys, private_bus: str, reference_root: Path, daemon_thread_factory
) -> None:
    transport = FakeTransport()
    module = LightingModule(transport_factory=lambda vid, pid: transport)
    daemon_thread_factory(reference_root, modules=[module])

    code, out, _ = _run(
        monkeypatch,
        capsys,
        private_bus,
        ["lighting", "set", "--preset", "all-red"],
    )
    assert code == 0
    assert len(transport.packets) == 8
    assert transport.packets[0] == protocol.build_select_zones_packet(1)
    assert transport.packets[1] == protocol.build_set_effect_packet(
        "steady", [(255, 0, 0)], 3.0, "left_to_right"
    )
    code, out, _ = _run(monkeypatch, capsys, private_bus, ["lighting", "get", "--json"])
    assert code == 0
    assert json.loads(out)["settings"]["colors"] == [[255, 0, 0]]

    transport.packets.clear()
    code, out, _ = _run(
        monkeypatch, capsys, private_bus, ["lighting", "off", "--save"]
    )
    assert code == 0
    assert transport.packets == [
        protocol.build_select_zones_packet(15),
        protocol.build_set_effect_packet("off", [(0, 0, 0)], 3.0, "left_to_right"),
        protocol.build_save_flash_packet(),
    ]
    code, out, _ = _run(monkeypatch, capsys, private_bus, ["lighting", "get", "--json"])
    assert code == 0
    assert json.loads(out)["settings"]["effect"] == "off"

    # A preset after "off" must turn steady lighting back on, not stay disabled.
    transport.packets.clear()
    code, _, _ = _run(
        monkeypatch, capsys, private_bus, ["lighting", "set", "--preset", "all-red"]
    )
    assert code == 0
    assert len(transport.packets) == 8
    assert protocol.build_save_flash_packet() not in transport.packets
    code, out, _ = _run(monkeypatch, capsys, private_bus, ["lighting", "get", "--json"])
    assert code == 0
    assert json.loads(out)["settings"]["effect"] == "steady"

    # Rainbow after a partial-zone steady apply must cover all four zones.
    code, _, _ = _run(
        monkeypatch,
        capsys,
        private_bus,
        [
            "lighting",
            "set",
            "--effect",
            "steady",
            "--colors",
            "ff0000",
            "00ff00",
            "--zones",
            "1,2",
        ],
    )
    assert code == 0
    transport.packets.clear()
    code, _, _ = _run(
        monkeypatch, capsys, private_bus, ["lighting", "set", "--preset", "rainbow"]
    )
    assert code == 0
    assert len(transport.packets) == 8
    code, out, _ = _run(monkeypatch, capsys, private_bus, ["lighting", "get", "--json"])
    assert code == 0
    settings = json.loads(out)["settings"]
    assert settings["effect"] == "steady"
    assert settings["zone_mask"] == 15
    assert len(settings["colors"]) == 4


def test_lighting_cli_validation_errors_and_missing_daemon(
    monkeypatch, capsys, private_bus: str, reference_root: Path, daemon_thread_factory
) -> None:
    transport = FakeTransport()
    module = LightingModule(transport_factory=lambda vid, pid: transport)
    daemon_thread_factory(reference_root, modules=[module])

    code, out, err = _run(monkeypatch, capsys, private_bus, ["lighting", "set"])
    assert code == 1
    assert out == ""
    assert "no lighting changes" in err.lower()
    assert transport.packets == []

    code, _, err = _run(
        monkeypatch, capsys, private_bus, ["lighting", "set", "--colors", "zzz"]
    )
    assert code == 1
    assert "invalid color" in err.lower()

    code, _, err = _run(
        monkeypatch, capsys, private_bus, ["lighting", "set", "--zones", "9"]
    )
    assert code == 1
    assert "zone" in err.lower()

    code, _, err = _run(
        monkeypatch,
        capsys,
        private_bus,
        ["lighting", "set", "--effect", "wave", "--speed", "1000"],
    )
    assert code == 1
    assert "speed" in err.lower()
    assert transport.packets == []


def test_lighting_cli_reports_missing_daemon_with_hint(
    monkeypatch, capsys, private_bus: str
) -> None:
    code, out, err = _run(monkeypatch, capsys, private_bus, ["lighting", "get"])
    assert code == 1
    assert out == ""
    assert "systemctl enable --now msi-centered" in err
