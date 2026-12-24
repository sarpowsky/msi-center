from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
from msi_test_helpers import KERNEL_RELEASE

from msi_center.backends.host import HostSystem
from msi_center.core.snapshot import collect_snapshot, dump_dict, status_dict


def test_collect_snapshot_on_reference_root(reference_root: Path) -> None:
    snapshot = collect_snapshot(HostSystem(root=reference_root))

    assert snapshot.kernel_release == KERNEL_RELEASE
    assert snapshot.identity.board_name == "MS-1585"
    assert snapshot.board_profile is not None
    assert snapshot.board_profile.id == "MS-1585"
    assert snapshot.msi_ec.loaded is False
    assert snapshot.ec_sys.write_support is True
    assert len(snapshot.hidraw_devices) == 1
    assert snapshot.hidraw_devices[0].vid == 0x1462
    assert snapshot.batteries[0].name == "BAT1"
    assert snapshot.leds == ()
    assert [t.name for t in snapshot.tools] == [
        "mcontrolcenter",
        "isw",
        "openrgb",
        "msi-perkeyrgb",
        "tlp",
        "power-profiles-daemon",
    ]


def test_status_dict_on_reference_root(reference_root: Path) -> None:
    snapshot = collect_snapshot(HostSystem(root=reference_root))
    payload = status_dict(snapshot)

    assert payload["version"] == "1.2.1"
    assert payload["device"]["sys_vendor"] == "Micro-Star International Co., Ltd."
    assert payload["device"]["product_name"] == "Katana 15 B12VGK"
    assert payload["device"]["board_name"] == "MS-1585"
    assert payload["device"]["bios_version"] == "E1585IMS.10A"
    assert payload["board_profile"] == "MS-1585"
    assert payload["kernel_release"] == KERNEL_RELEASE
    assert payload["temperatures"] == [
        {
            "chip": "coretemp",
            "label": "Package id 0",
            "value_c": 55,
            "source": "hwmon7/temp1",
        }
    ]
    assert payload["fans"] == [
        {
            "chip": "msi_wmi_platform",
            "label": "fan1",
            "value": 3582,
            "unit": "RPM",
            "source": "hwmon4/fan1",
        },
        {
            "chip": "msi_wmi_platform",
            "label": "fan2",
            "value": 3582,
            "unit": "RPM",
            "source": "hwmon4/fan2",
        },
    ]
    assert payload["batteries"] == [
        {
            "name": "BAT1",
            "capacity_percent": 98,
            "status": "Not charging",
            "charge_limit": None,
            "charge_start": None,
            "health_percent": None,
        }
    ]
    assert payload["msi_ec"] == {"present": False, "attributes": {}}
    serialized = json.dumps(payload)
    assert "TOPSECRET" not in serialized
    assert "17103BA94000" not in serialized


def test_status_dict_includes_msi_ec_readings_on_healthy_root(healthy_root: Path) -> None:
    payload = status_dict(collect_snapshot(HostSystem(root=healthy_root)))

    assert payload["board_profile"] == "MS-1585"
    assert payload["batteries"][0]["charge_limit"] == 80
    assert payload["batteries"][0]["charge_start"] == 70
    assert {"chip": "msi_ec", "label": "CPU", "value_c": 50, "source": "msi_ec/cpu"} in payload[
        "temperatures"
    ]
    assert {"chip": "msi_ec", "label": "GPU", "value_c": 45, "source": "msi_ec/gpu"} in payload[
        "temperatures"
    ]
    assert {
        "chip": "msi_ec",
        "label": "CPU",
        "value": 35,
        "unit": "%",
        "source": "msi_ec/cpu",
    } in payload["fans"]
    assert {
        "chip": "msi_ec",
        "label": "GPU",
        "value": 30,
        "unit": "%",
        "source": "msi_ec/gpu",
    } in payload["fans"]
    assert payload["msi_ec"] == {
        "present": True,
        "attributes": {
            "available_fan_modes": "auto\nsilent\nbasic\nadvanced",
            "available_shift_modes": "eco\ncomfort\nsport\nturbo",
            "cooler_boost": "off",
            "fan_mode": "auto",
            "fn_key": "left",
            "fw_release_date": "2024-01-01",
            "fw_version": "15A",
            "shift_mode": "comfort",
            "super_battery": "off",
            "webcam": "on",
        },
    }


def test_dump_dict_is_allowlisted_and_redacted(reference_root: Path) -> None:
    snapshot = collect_snapshot(HostSystem(root=reference_root))
    dump = dump_dict(snapshot)
    serialized = json.dumps(dump)

    assert set(dump["device"]) == {
        "sys_vendor",
        "product_name",
        "product_version",
        "board_name",
        "bios_version",
    }
    assert dump["kernel_release"] == KERNEL_RELEASE
    assert dump["msi_ec"]["loaded"] is False
    assert dump["msi_ec"]["module_file"] == (
        f"/lib/modules/{KERNEL_RELEASE}/updates/dkms/msi-ec.ko.zst"
    )
    assert dump["msi_ec"]["module_source"] == "dkms"
    assert dump["ec_sys"] == {
        "loaded": True,
        "write_support": True,
        "write_support_configured": True,
        "write_support_config_files": ["/etc/modprobe.d/isw-ec_sys.conf"],
    }
    assert dump["hidraw"][0]["vid"] == "0x1462"
    assert dump["hidraw"][0]["pid"] == "0x1601"
    assert dump["hidraw"][0]["node"] == "/dev/hidraw0"
    assert dump["hidraw"][0]["world_writable"] is True
    assert "TOPSECRET" not in serialized
    assert "17103BA94000" not in serialized


@pytest.mark.parametrize(
    ("driver_version", "speed", "unit"),
    [
        ("0.12", 35, "%"),
        ("0.18", 100, "%"),
        ("0.19", 5925, "RPM"),
        ("0.19", 0, "RPM"),  # a stopped fan must not flip the unit
        ("1.0", 0, "RPM"),
        ("0.18", 5925, "RPM"),  # pre-bump builds of the RPM change
        (None, 35, "%"),
        (None, 5925, "RPM"),
        ("unknown", 35, "%"),
    ],
)
def test_msi_ec_fan_unit_follows_driver_version(
    healthy_root: Path, driver_version: str | None, speed: int, unit: str
) -> None:
    snapshot = collect_snapshot(HostSystem(root=healthy_root))
    msi_ec = replace(
        snapshot.msi_ec,
        module_version=driver_version,
        cpu_fan_speed=speed,
        gpu_fan_speed=0,
    )
    payload = status_dict(replace(snapshot, msi_ec=msi_ec))

    fans = [fan for fan in payload["fans"] if fan["chip"] == "msi_ec"]
    assert [(fan["label"], fan["value"], fan["unit"]) for fan in fans] == [
        ("CPU", speed, unit),
        ("GPU", 0, unit),
    ]
