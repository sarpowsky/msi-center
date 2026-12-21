from __future__ import annotations

import json
from pathlib import Path

import pytest
from msi_test_helpers import write_text

from msi_center.backends.host import HostSystem
from msi_center.backends.msi_ec import MSI_EC_BASE
from msi_center.core.errors import ValidationError
from msi_center.core.modules import ApplyOptions, DeviceContext, ModuleStatus
from msi_center.core.snapshot import collect_snapshot
from msi_center.modules.system import SystemModule


def _probe(root: Path) -> tuple[SystemModule, ModuleStatus]:
    host = HostSystem(root=root)
    snapshot = collect_snapshot(host)
    module = SystemModule()
    status = module.probe(DeviceContext(snapshot, host))
    return module, status


def test_dashboard_state_on_reference_root(healthy_root: Path, reference_root: Path) -> None:
    module, status = _probe(reference_root)
    assert status.state == "available"
    assert "system.telemetry" in status.capabilities
    assert "system.device_info" in status.capabilities
    state = module.get_state()
    assert state["available"] is True
    assert state["status"] == "available"
    assert state["reason"] is None
    assert state["device"] == {
        "sys_vendor": "Micro-Star International Co., Ltd.",
        "product_name": "Katana 15 B12VGK",
        "product_version": "REV:1.0",
        "board_name": "MS-1585",
        "bios_version": "E1585IMS.10A",
        "board_profile": "MS-1585",
        "kernel_release": "7.0.9-1-cachyos",
        "msi_ec_fw_version": None,
        "msi_ec_fw_release_date": None,
        "msi_ec_module_version": None,
        "msi_ec_module_source": "dkms",
    }
    assert {
        "chip": "coretemp",
        "label": "Package id 0",
        "value_c": 55,
        "source": "hwmon7/temp1",
    } in state["temperatures"]
    assert {
        "chip": "msi_wmi_platform",
        "label": "fan1",
        "value": 3582,
        "unit": "RPM",
        "source": "hwmon4/fan1",
    } in state["fans"]
    assert state["battery"] == [
        {
            "name": "BAT1",
            "capacity_percent": 98,
            "status": "Not charging",
            "health_percent": None,
            "charge_limit": None,
            "charge_start": None,
        }
    ]
    assert state["performance"] == {
        "shift_mode": None,
        "fan_mode": None,
        "cooler_boost": None,
        "super_battery": None,
    }
    warning_codes = {warning["code"] for warning in state["warnings"]}
    assert "msi_ec_unsupported_firmware" in warning_codes
    assert "ec_sys_write_support" in warning_codes
    assert all(warning["severity"] in {"high", "medium"} for warning in state["warnings"])

    healthy_module, healthy_status = _probe(healthy_root)
    assert healthy_status.state == "available"
    healthy_state = healthy_module.get_state()
    assert healthy_state["warnings"] == []
    assert healthy_state["performance"] == {
        "shift_mode": "comfort",
        "fan_mode": "auto",
        "cooler_boost": False,
        "super_battery": False,
    }
    assert healthy_state["device"]["msi_ec_fw_version"] == "15A"
    assert healthy_state["device"]["msi_ec_fw_release_date"] == "2024-01-01"
    assert healthy_state["device"]["msi_ec_module_version"] == "0.12"
    assert {
        "chip": "msi_ec",
        "label": "CPU",
        "value_c": 50,
        "source": "msi_ec/cpu",
    } in healthy_state["temperatures"]
    assert {
        "chip": "msi_ec",
        "label": "CPU",
        "value": 35,
        "unit": "%",
        "source": "msi_ec/cpu",
    } in healthy_state["fans"]
    assert healthy_state["battery"][0]["health_percent"] == 83
    assert healthy_state["battery"][0]["charge_limit"] == 80


def test_dashboard_empty_root_degraded_and_read_only(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    module, status = _probe(empty)
    assert status.state == "degraded"
    assert status.reason == "telemetry_unavailable"
    state = module.get_state()
    assert state["available"] is False
    assert state["status"] == "degraded"
    assert state["reason"] == "telemetry_unavailable"
    assert module.schema().specs == ()
    with pytest.raises(ValidationError):
        module.apply({"anything": 1}, ApplyOptions())
    with pytest.raises(ValidationError):
        module.on_profile({}, ApplyOptions())
    with pytest.raises(ValidationError):
        module.on_boot_restore({})
    assert module.export_profile() == {}


def test_dashboard_state_refreshes_after_update_snapshot(healthy_root: Path) -> None:
    module, status = _probe(healthy_root)
    assert status.state == "available"
    write_text(healthy_root, f"{MSI_EC_BASE}/cpu/realtime_temperature", "61\n")
    write_text(healthy_root, f"{MSI_EC_BASE}/shift_mode", "turbo\n")
    host = HostSystem(root=healthy_root)
    module.update_snapshot(collect_snapshot(host))
    state = module.get_state()
    assert {
        "chip": "msi_ec",
        "label": "CPU",
        "value_c": 61,
        "source": "msi_ec/cpu",
    } in state["temperatures"]
    assert state["performance"]["shift_mode"] == "turbo"


def test_dashboard_recovers_from_degraded_after_update_snapshot(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    module, status = _probe(empty)
    assert status.state == "degraded"
    write_text(empty, "/sys/class/hwmon/hwmon0/name", "coretemp\n")
    write_text(empty, "/sys/class/hwmon/hwmon0/temp1_input", "51000\n")
    module.update_snapshot(collect_snapshot(HostSystem(root=empty)))
    state = module.get_state()
    assert state["available"] is True
    assert state["status"] == "available"
    assert state["reason"] is None
    assert state["temperatures"][0]["value_c"] == 51


def test_dashboard_state_never_leaks_serials_or_hid_uniq(reference_root: Path) -> None:
    module, _ = _probe(reference_root)
    serialized = json.dumps(module.get_state())
    assert "TOPSECRET" not in serialized
    assert "17103BA94000" not in serialized


def test_dashboard_warnings_ignore_low_severity(reference_root: Path) -> None:
    module, _ = _probe(reference_root)
    codes = [warning["code"] for warning in module.get_state()["warnings"]]
    assert "legacy_install" not in codes
    assert "competing_tool_installed" not in codes
    assert "board_profile_matched" not in codes
