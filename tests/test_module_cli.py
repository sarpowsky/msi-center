from __future__ import annotations

import json
from pathlib import Path

import pytest
from msi_trivial_module import TrivialModule

from msi_center.clients.cli import main
from msi_center.clients.module_cli import (
    build_module_patch,
    render_module_state,
)
from msi_center.core.errors import ValidationError
from msi_center.core.modules import ApplyOptions, ApplyResult
from msi_center.modules.battery import BatteryModule
from msi_center.modules.performance import PerformanceModule
from msi_center.modules.system import SystemModule

SCHEMA = {
    "settings": [
        {"key": "shift_mode", "kind": "enum", "choices": ["eco", "comfort", "turbo"]},
        {"key": "cooler_boost", "kind": "bool", "choices": []},
        {"key": "charge_limit", "kind": "int", "min_value": 0, "max_value": 100},
        {"key": "speed", "kind": "duration"},
    ]
}


def test_build_module_patch_parses_schema_types() -> None:
    patch = build_module_patch(
        ["shift_mode=turbo", "cooler_boost=on", "charge_limit=70", "speed=1.5"], SCHEMA
    )
    assert patch == {
        "shift_mode": "turbo",
        "cooler_boost": True,
        "charge_limit": 70,
        "speed": 1.5,
    }
    assert build_module_patch(["cooler_boost=false"], SCHEMA) == {"cooler_boost": False}


@pytest.mark.parametrize(
    "assignment",
    [
        "noequals",
        "=value",
        "unknown=1",
        "cooler_boost=maybe",
        "charge_limit=abc",
        "charge_limit=80.5",
        "speed=nan",
        "speed=inf",
    ],
)
def test_build_module_patch_rejects_invalid_assignments(assignment: str) -> None:
    with pytest.raises(ValidationError):
        build_module_patch([assignment], SCHEMA)


def test_render_module_state_includes_nested_values() -> None:
    text = render_module_state(
        "battery",
        {
            "available": True,
            "settings": {"charge_limit": 70, "super_battery": False},
            "charge_start": 60,
            "battery": [{"name": "BAT1", "capacity_percent": 75}],
        },
    )
    assert "Battery state:" in text
    assert "charge_limit: 70" in text
    assert "super_battery: false" in text
    assert "charge_start: 60" in text
    assert "name: BAT1" in text


def _run_cli(monkeypatch, capsys, bus_address: str, argv: list[str]) -> tuple[int, str, str]:
    monkeypatch.setenv("MSI_CENTER_BUS_ADDRESS", bus_address)
    code = main(argv)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_module_cli_against_daemon(
    monkeypatch,
    capsys,
    private_bus: str,
    healthy_root: Path,
    daemon_thread_factory,
) -> None:
    daemon_thread_factory(
        healthy_root,
        modules=[PerformanceModule(), BatteryModule(), SystemModule()],
    )

    code, out, err = _run_cli(monkeypatch, capsys, private_bus, ["module", "list", "--json"])
    assert code == 0 and err == ""
    modules = {item["id"]: item for item in json.loads(out)}
    assert modules["performance"]["status"] == "available"
    assert modules["system"]["status"] == "available"

    code, out, err = _run_cli(
        monkeypatch, capsys, private_bus, ["module", "schema", "performance", "--json"]
    )
    assert code == 0 and err == ""
    assert [item["key"] for item in json.loads(out)["settings"]] == [
        "shift_mode",
        "fan_mode",
        "cooler_boost",
    ]

    code, out, err = _run_cli(
        monkeypatch, capsys, private_bus, ["module", "state", "performance", "--json"]
    )
    assert code == 0 and err == ""
    assert json.loads(out)["settings"]["shift_mode"] == "comfort"

    code, out, err = _run_cli(
        monkeypatch,
        capsys,
        private_bus,
        [
            "module",
            "set",
            "performance",
            "shift_mode=turbo",
            "cooler_boost=on",
            "--json",
        ],
    )
    assert code == 0 and err == ""
    payload = json.loads(out)
    assert payload["result"]["applied"] == {"shift_mode": "turbo", "cooler_boost": True}
    assert payload["result"]["verification"] == "read_back"
    assert payload["state"]["settings"] == {
        "shift_mode": "turbo",
        "fan_mode": "auto",
        "cooler_boost": True,
    }

    code, out, err = _run_cli(
        monkeypatch,
        capsys,
        private_bus,
        ["module", "set", "battery", "charge_limit=70"],
    )
    assert code == 0 and err == ""
    assert "Applied battery" in out
    assert "charge_limit: 70" in out
    assert "charge_start: 60" in out

    code, out, err = _run_cli(monkeypatch, capsys, private_bus, ["module", "list"])
    assert code == 0 and err == ""
    assert "performance" in out
    assert "available" in out

    code, out, err = _run_cli(
        monkeypatch,
        capsys,
        private_bus,
        ["module", "state", "system", "--json"],
    )
    assert code == 0 and err == ""
    assert json.loads(out)["performance"]["fan_mode"] == "auto"

    code, out, err = _run_cli(
        monkeypatch,
        capsys,
        private_bus,
        ["module", "set", "performance", "shift_mode=bogus"],
    )
    assert code == 1
    assert "error:" in err

    code, out, err = _run_cli(
        monkeypatch, capsys, private_bus, ["module", "state", "missing"]
    )
    assert code == 1
    assert "error:" in err


class _ApplyErrorModule(TrivialModule):
    def apply(self, patch, options: ApplyOptions) -> ApplyResult:
        return ApplyResult(
            module=self.name,
            requested=dict(patch),
            applied={},
            read_back={"value": 5, "enabled": False, "ec_curve": []},
            verification="read_back",
            warnings=("example warning",),
            errors=("value: read-back mismatch: requested 4, actual 5",),
        )


def test_module_set_reports_apply_errors_with_nonzero_exit(
    monkeypatch,
    capsys,
    private_bus: str,
    reference_root: Path,
    daemon_thread_factory,
) -> None:
    daemon_thread_factory(reference_root, modules=[_ApplyErrorModule()])
    code, out, err = _run_cli(
        monkeypatch, capsys, private_bus, ["module", "set", "trivial", "value=4", "--json"]
    )
    assert code == 1
    payload = json.loads(out)
    assert payload["result"]["errors"] == [
        "value: read-back mismatch: requested 4, actual 5"
    ]
    assert "error:" in err
    assert "read-back mismatch" in err

    code, out, err = _run_cli(
        monkeypatch, capsys, private_bus, ["module", "set", "trivial", "value=4"]
    )
    assert code == 1
    assert "error:" in err
    assert "read-back mismatch" in err
    assert "warning: example warning" in out


def test_module_set_unavailable_module_reports_reason(
    monkeypatch,
    capsys,
    private_bus: str,
    reference_root: Path,
    daemon_thread_factory,
) -> None:
    daemon_thread_factory(
        reference_root,
        modules=[PerformanceModule(), SystemModule()],
    )
    code, out, err = _run_cli(
        monkeypatch,
        capsys,
        private_bus,
        ["module", "set", "performance", "shift_mode=eco"],
    )
    assert code == 1
    assert "unavailable" in err
    assert "msi_ec_unsupported_firmware" in err
    assert "unknown setting" not in err

    code, out, err = _run_cli(
        monkeypatch,
        capsys,
        private_bus,
        ["module", "set", "system", "value=1"],
    )
    assert code == 1
    assert "no configurable settings" in err


def test_status_text_includes_battery_health(
    monkeypatch,
    capsys,
    private_bus: str,
    healthy_root: Path,
    daemon_factory,
) -> None:
    daemon_factory(healthy_root)
    code, out, err = _run_cli(monkeypatch, capsys, private_bus, ["status"])
    assert code == 0 and err == ""
    assert "health: 83%" in out
