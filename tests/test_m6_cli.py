from __future__ import annotations

import json
from pathlib import Path

import pytest

from msi_center.clients.cli import main
from msi_center.clients.module_cli import (
    build_module_patch,
    parse_curve,
    render_module_schema,
)
from msi_center.core.errors import ValidationError
from msi_center.modules.system_controls import SystemControlsModule

CURVE_SCHEMA = {
    "settings": [
        {"key": "curve", "kind": "curve", "min_items": 2, "max_items": 5},
        {"key": "mode", "kind": "enum", "choices": ["auto", "custom"]},
    ]
}


def test_module_cli_parses_curve_assignments() -> None:
    patch = build_module_patch(
        ["curve=40:30, 60:70,80:100", "mode=custom"], CURVE_SCHEMA
    )
    assert patch == {
        "curve": [[40, 30], [60, 70], [80, 100]],
        "mode": "custom",
    }
    assert parse_curve("40:30", "curve") == [[40, 30]]

    for bad in ("", "40:30,", "40:30,,60:70", "bad", "40:abc", "40:30:10", ",:", "notint:5"):
        with pytest.raises(ValidationError):
            parse_curve(bad, "curve")


def _run(monkeypatch, capsys, bus_address: str, argv: list[str]) -> tuple[int, str, str]:
    monkeypatch.setenv("MSI_CENTER_BUS_ADDRESS", bus_address)
    code = main(argv)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_system_controls_module_cli_roundtrip(
    monkeypatch,
    capsys,
    private_bus: str,
    healthy_root: Path,
    daemon_thread_factory,
) -> None:
    daemon_thread_factory(healthy_root, modules=[SystemControlsModule()])

    code, out, err = _run(monkeypatch, capsys, private_bus, ["module", "list", "--json"])
    assert code == 0 and err == ""
    modules = {item["id"]: item for item in json.loads(out)}
    assert modules["system_controls"]["status"] == "available"

    code, out, err = _run(
        monkeypatch,
        capsys,
        private_bus,
        ["module", "schema", "system_controls", "--json"],
    )
    assert code == 0 and err == ""
    keys = [item["key"] for item in json.loads(out)["settings"]]
    assert keys == ["webcam", "fn_key"]

    code, out, err = _run(
        monkeypatch,
        capsys,
        private_bus,
        ["module", "state", "system_controls", "--json"],
    )
    assert code == 0 and err == ""
    assert json.loads(out)["settings"] == {"webcam": True, "fn_key": "left"}

    code, out, err = _run(
        monkeypatch,
        capsys,
        private_bus,
        [
            "module",
            "set",
            "system_controls",
            "webcam=off",
            "fn_key=right",
            "--json",
        ],
    )
    assert code == 0 and err == ""
    payload = json.loads(out)
    assert payload["result"]["applied"] == {"webcam": False, "fn_key": "right"}
    assert payload["result"]["verification"] == "read_back"
    assert payload["state"]["settings"] == {"webcam": False, "fn_key": "right"}

    code, out, err = _run(
        monkeypatch,
        capsys,
        private_bus,
        ["module", "set", "system_controls", "fn_key=middle"],
    )
    assert code == 1 and "error:" in err


def test_module_cli_schema_marks_experimental_settings() -> None:
    text = render_module_schema(
        "fan_thermal",
        {
            "settings": [
                {
                    "key": "mode",
                    "kind": "enum",
                    "label": "Fan curve mode",
                    "choices": ["auto", "custom"],
                    "persist": "session_only",
                    "risk": "experimental",
                }
            ]
        },
    )
    assert "risk: experimental" in text
    assert "persist: session_only" in text
