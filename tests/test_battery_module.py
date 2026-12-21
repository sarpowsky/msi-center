from __future__ import annotations

from pathlib import Path

import pytest
from msi_test_helpers import write_text

from msi_center.backends.host import HostSystem
from msi_center.backends.msi_ec import MSI_EC_BASE
from msi_center.backends.power_supply import charge_limit_path
from msi_center.core.errors import UnavailableError, ValidationError
from msi_center.core.modules import ApplyOptions, DeviceContext, ModuleStatus
from msi_center.core.snapshot import collect_snapshot
from msi_center.modules.battery import BatteryModule


def _probe(root: Path) -> tuple[BatteryModule, ModuleStatus]:
    host = HostSystem(root=root)
    snapshot = collect_snapshot(host)
    module = BatteryModule()
    status = module.probe(DeviceContext(snapshot, host))
    return module, status


def test_probe_exposes_charge_limit_and_super_battery(healthy_root: Path) -> None:
    module, status = _probe(healthy_root)
    assert status.state == "available"
    assert status.reason is None
    assert set(status.capabilities) == {"battery.charge_limit", "battery.super_battery"}
    cap = status.capabilities["battery.charge_limit"]
    assert cap["min"] == 0
    assert cap["max"] == 100
    assert cap["current"] == 80
    assert cap["start_threshold"] == 70
    assert cap["start_derived"] is True
    assert cap["source"] == charge_limit_path("BAT1")
    assert status.capabilities["battery.super_battery"]["current"] is False

    schema = module.schema()
    assert [spec.key for spec in schema.specs] == ["charge_limit", "super_battery"]
    limit_spec = schema.spec("charge_limit")
    assert limit_spec is not None
    assert limit_spec.kind == "int"
    assert limit_spec.min_value == 0
    assert limit_spec.max_value == 100
    assert limit_spec.unit == "%"
    assert limit_spec.persist == "daemon"
    super_spec = schema.spec("super_battery")
    assert super_spec is not None
    assert super_spec.kind == "bool"

    assert module.get_state() == {
        "available": True,
        "reason": None,
        "settings": {"charge_limit": 80, "super_battery": False},
        "charge_start": 70,
        "charge_start_derived": True,
        "battery": [
            {
                "name": "BAT1",
                "capacity_percent": 75,
                "status": "Discharging",
                "health_percent": 83,
            }
        ],
        "warnings": [],
        "verification": "read_back",
    }


def test_derived_start_threshold_when_absent(healthy_root: Path) -> None:
    (healthy_root / "sys/class/power_supply/BAT1/charge_control_start_threshold").unlink()
    module, status = _probe(healthy_root)
    assert status.capabilities["battery.charge_limit"]["start_threshold"] == 70
    assert status.capabilities["battery.charge_limit"]["start_derived"] is True
    state = module.get_state()
    assert state["charge_start"] == 70
    assert state["charge_start_derived"] is True

    write_text(
        healthy_root,
        "/sys/class/power_supply/BAT1/charge_control_end_threshold",
        "5\n",
    )
    module, _ = _probe(healthy_root)
    assert module.get_state()["charge_start"] == 0


def test_partial_capabilities_and_reasons(
    reference_root: Path, healthy_root: Path, tmp_path: Path
) -> None:
    module, status = _probe(reference_root)
    assert status.state == "unavailable"
    assert status.reason == "msi_ec_unsupported_firmware"
    assert module.schema().specs == ()
    assert module.get_state()["available"] is False
    assert module.get_state()["reason"] == "msi_ec_unsupported_firmware"
    assert module.get_state()["battery"][0]["name"] == "BAT1"
    assert module.get_state()["battery"][0]["capacity_percent"] == 98
    with pytest.raises(UnavailableError):
        module.apply({"charge_limit": 60}, ApplyOptions())
    with pytest.raises(UnavailableError):
        module.on_boot_restore({"charge_limit": 60})
    assert module.export_profile() == {}

    no_ec = tmp_path / "no_ec"
    write_text(no_ec, "/sys/class/power_supply/BAT1/type", "Battery\n")
    write_text(no_ec, "/sys/class/power_supply/BAT1/capacity", "50\n")
    write_text(
        no_ec,
        "/sys/class/power_supply/BAT1/charge_control_end_threshold",
        "80\n",
    )
    module, status = _probe(no_ec)
    assert status.state == "available"
    assert list(status.capabilities) == ["battery.charge_limit"]
    assert [spec.key for spec in module.schema().specs] == ["charge_limit"]
    assert module.get_state()["settings"] == {"charge_limit": 80}

    super_only = tmp_path / "super_only"
    write_text(super_only, "/proc/modules", "msi_ec 20480 0 - Live 0x0\n")
    write_text(super_only, "/sys/module/msi_ec/version", "0.12\n")
    write_text(super_only, f"{MSI_EC_BASE}/super_battery", "off\n")
    module, status = _probe(super_only)
    assert status.state == "available"
    assert list(status.capabilities) == ["battery.super_battery"]
    assert [spec.key for spec in module.schema().specs] == ["super_battery"]
    assert module.get_state()["battery"] == []

    empty = tmp_path / "empty"
    empty.mkdir()
    _module, status = _probe(empty)
    assert status.state == "unavailable"
    assert status.reason == "battery_missing"

    # A system battery without threshold and no msi-ec module installed.
    battery_only = tmp_path / "battery_only"
    write_text(battery_only, "/sys/class/power_supply/BAT1/type", "Battery\n")
    write_text(battery_only, "/sys/class/power_supply/BAT1/capacity", "50\n")
    _module, status = _probe(battery_only)
    assert status.state == "unavailable"
    assert status.reason == "msi_ec_missing"

    unreadable = tmp_path / "unreadable"
    write_text(unreadable, "/sys/class/power_supply/BAT1/type", "Battery\n")
    write_text(unreadable, "/sys/class/power_supply/BAT1/capacity", "50\n")
    threshold = unreadable / "sys/class/power_supply/BAT1/charge_control_end_threshold"
    threshold.mkdir(parents=True)
    module, status = _probe(unreadable)
    assert status.state == "unavailable"
    assert status.reason == "permission_denied"
    assert module.get_state()["reason"] == "permission_denied"


def test_probe_skips_unreadable_first_battery_for_second_readable(tmp_path: Path) -> None:
    for name in ("BAT1", "BAT2"):
        write_text(tmp_path, f"/sys/class/power_supply/{name}/type", "Battery\n")
        write_text(tmp_path, f"/sys/class/power_supply/{name}/capacity", "50\n")
    (tmp_path / "sys/class/power_supply/BAT1/charge_control_end_threshold").mkdir(
        parents=True
    )
    write_text(
        tmp_path,
        "/sys/class/power_supply/BAT2/charge_control_end_threshold",
        "75\n",
    )
    module, status = _probe(tmp_path)
    assert status.state == "available"
    cap = status.capabilities["battery.charge_limit"]
    assert cap["current"] == 75
    assert cap["source"].endswith("/BAT2/charge_control_end_threshold")
    assert module.get_state()["settings"] == {"charge_limit": 75}


def test_apply_writes_reads_back_and_validates(healthy_root: Path) -> None:
    module, _ = _probe(healthy_root)
    result = module.apply({"charge_limit": 60, "super_battery": True}, ApplyOptions())
    assert result.verification == "read_back"
    assert result.applied == {"charge_limit": 60, "super_battery": True}
    assert result.read_back == {"charge_limit": 60, "super_battery": True}
    assert result.errors == ()
    assert any("shift mode" in warning for warning in result.warnings)
    assert (
        healthy_root / "sys/class/power_supply/BAT1/charge_control_end_threshold"
    ).read_text().strip() == "60"
    assert (healthy_root / f"{MSI_EC_BASE.lstrip('/')}/super_battery").read_text().strip() == "on"
    state = module.get_state()
    assert state["settings"] == {"charge_limit": 60, "super_battery": True}
    assert state["charge_start"] == 50
    assert state["charge_start_derived"] is True

    before = (
        healthy_root / "sys/class/power_supply/BAT1/charge_control_end_threshold"
    ).read_text()
    for patch in (
        {"charge_limit": 101},
        {"charge_limit": -1},
        {"charge_limit": True},
        {"charge_limit": "80"},
        {"charge_limit": 80.5},
        {"super_battery": "yes"},
        {"unknown": 1},
        {},
    ):
        with pytest.raises(ValidationError):
            module.apply(patch, ApplyOptions())
    assert (
        healthy_root / "sys/class/power_supply/BAT1/charge_control_end_threshold"
    ).read_text() == before


def test_apply_readback_mismatch_reports_error(healthy_root: Path) -> None:
    class CoercingHost(HostSystem):
        def write_text(self, absolute: str, content: str) -> None:
            if absolute.endswith("/charge_control_end_threshold"):
                super().write_text(absolute, "85\n")
            else:
                super().write_text(absolute, content)

    host = CoercingHost(root=healthy_root)
    module = BatteryModule()
    module.probe(DeviceContext(collect_snapshot(host), host))
    result = module.apply({"charge_limit": 60}, ApplyOptions())
    assert result.applied == {}
    assert result.read_back == {"charge_limit": 85}
    assert any("charge_limit" in error and "mismatch" in error for error in result.errors)


def test_apply_partial_write_failure_is_explicit(healthy_root: Path) -> None:
    module, _ = _probe(healthy_root)
    base = healthy_root / MSI_EC_BASE.lstrip("/")
    (base / "super_battery").unlink()
    (base / "super_battery").mkdir()
    result = module.apply({"charge_limit": 65, "super_battery": True}, ApplyOptions())
    assert result.applied == {"charge_limit": 65}
    assert any("super_battery" in error for error in result.errors)


def test_competing_power_manager_warnings(healthy_root: Path) -> None:
    write_text(healthy_root, "/usr/bin/tlp", "")
    write_text(healthy_root, "/usr/bin/powerprofilesctl", "")
    module, _ = _probe(healthy_root)
    warnings = module.get_state()["warnings"]
    assert any("tlp" in warning for warning in warnings)
    assert any("power-profiles-daemon" in warning for warning in warnings)
    result = module.apply({"charge_limit": 70}, ApplyOptions())
    assert any("tlp" in warning for warning in result.warnings)
    assert not any("shift mode" in warning for warning in result.warnings)


def test_profile_and_boot_restore(healthy_root: Path) -> None:
    module, _ = _probe(healthy_root)
    assert module.export_profile() == {"charge_limit": 80, "super_battery": False}
    on_profile = module.on_profile({"charge_limit": 70}, ApplyOptions())
    assert on_profile.applied == {"charge_limit": 70}
    restored = module.on_boot_restore({"super_battery": True})
    assert restored.applied == {"super_battery": True}
    assert module.get_state()["settings"]["super_battery"] is True
