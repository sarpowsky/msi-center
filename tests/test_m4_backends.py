from __future__ import annotations

from pathlib import Path

import pytest
from msi_test_helpers import make_dir, write_text

from msi_center.backends.host import HostSystem
from msi_center.backends.msi_ec import (
    MSI_EC_BASE,
    MsiEcBackend,
    split_choices,
)
from msi_center.backends.power_supply import (
    read_batteries,
    write_charge_control_end_threshold,
)
from msi_center.core.errors import BackendError


def test_host_write_text_under_root_and_rejects_unsafe_paths(tmp_path: Path) -> None:
    host = HostSystem(root=tmp_path)
    write_text(tmp_path, "/sys/example/value", "0\n")
    host.write_text("/sys/example/value", "42\n")
    assert host.read_text("/sys/example/value") == "42"

    with pytest.raises(ValueError):
        host.write_text("relative/value", "x")
    with pytest.raises(ValueError):
        host.write_text("/sys/../escape", "x")


def test_host_write_text_does_not_create_missing_files(tmp_path: Path) -> None:
    make_dir(tmp_path, "/sys/example")
    host = HostSystem(root=tmp_path)
    with pytest.raises(FileNotFoundError):
        host.write_text("/sys/example/missing", "42\n")
    assert not (tmp_path / "sys/example/missing").exists()


def test_msi_ec_backend_rejects_control_chars_and_missing_attr_file(
    healthy_root: Path,
) -> None:
    base = healthy_root / MSI_EC_BASE.lstrip("/")
    backend = MsiEcBackend(HostSystem(root=healthy_root))
    with pytest.raises(ValueError):
        backend.write_attribute("shift_mode", "eco\x00sport")
    (base / "fan_mode").unlink()
    with pytest.raises(BackendError):
        backend.write_attribute("fan_mode", "silent")
    assert not (base / "fan_mode").exists()


def test_battery_write_missing_threshold_does_not_create_file(healthy_root: Path) -> None:
    host = HostSystem(root=healthy_root)
    threshold = healthy_root / "sys/class/power_supply/BAT1/charge_control_end_threshold"
    threshold.unlink()
    with pytest.raises(BackendError):
        write_charge_control_end_threshold(host, "BAT1", 60)
    assert not threshold.exists()


def test_split_choices_handles_newlines_spaces_and_duplicates() -> None:
    assert split_choices("eco\ncomfort\nsport\nturbo") == ("eco", "comfort", "sport", "turbo")
    assert split_choices("auto  silent\n\nauto\n") == ("auto", "silent")
    assert split_choices(None) == ()
    assert split_choices("   ") == ()


def test_msi_ec_backend_reads_choices_and_writes_allowlisted_attributes(
    healthy_root: Path,
) -> None:
    host = HostSystem(root=healthy_root)
    backend = MsiEcBackend(host)

    assert backend.choices("available_shift_modes") == ("eco", "comfort", "sport", "turbo")
    assert backend.choices("available_fan_modes") == ("auto", "silent", "basic", "advanced")
    assert backend.read_attribute("shift_mode") == "comfort"
    assert backend.read_bool("cooler_boost") is False
    assert backend.attribute_exists("cooler_boost") is True
    assert backend.source("shift_mode") == f"{MSI_EC_BASE}/shift_mode"

    backend.write_attribute("shift_mode", "turbo")
    assert backend.read_attribute("shift_mode") == "turbo"
    backend.write_attribute("cooler_boost", "on")
    assert backend.read_bool("cooler_boost") is True
    backend.write_attribute("super_battery", "on")
    assert backend.read_bool("super_battery") is True


def test_msi_ec_backend_rejects_non_allowlisted_and_unsafe_values(
    healthy_root: Path,
) -> None:
    backend = MsiEcBackend(HostSystem(root=healthy_root))
    with pytest.raises(ValueError):
        backend.read_attribute("fw_version;rm -rf /")
    with pytest.raises(ValueError):
        backend.read_attribute("cpu/realtime_temperature")
    with pytest.raises(ValueError):
        backend.write_attribute("fw_version", "hacked")
    with pytest.raises(ValueError):
        backend.write_attribute("shift_mode", "eco\nsport")
    with pytest.raises(ValueError):
        backend.write_attribute("shift_mode", "")


def test_msi_ec_backend_missing_attribute_returns_none_and_write_failure_raises(
    tmp_path: Path,
) -> None:
    backend = MsiEcBackend(HostSystem(root=tmp_path))
    assert backend.read_attribute("shift_mode") is None
    assert backend.choices("available_shift_modes") == ()
    assert backend.read_bool("cooler_boost") is None
    with pytest.raises(BackendError):
        backend.write_attribute("shift_mode", "eco")


def test_power_supply_reads_health_percentage_from_energy_or_charge(tmp_path: Path) -> None:
    base = "/sys/class/power_supply/BAT1"
    write_text(tmp_path, f"{base}/type", "Battery\n")
    write_text(tmp_path, f"{base}/capacity", "80\n")
    write_text(tmp_path, f"{base}/status", "Charging\n")
    write_text(tmp_path, f"{base}/energy_full", "50000000\n")
    write_text(tmp_path, f"{base}/energy_full_design", "60000000\n")
    batteries = read_batteries(HostSystem(root=tmp_path))
    assert batteries[0].health_percent == 83

    write_text(tmp_path, base + "/energy_full", "nope\n")
    write_text(tmp_path, f"{base}/charge_full", "4000000\n")
    write_text(tmp_path, f"{base}/charge_full_design", "5000000\n")
    batteries = read_batteries(HostSystem(root=tmp_path))
    assert batteries[0].health_percent == 80

    write_text(tmp_path, f"{base}/charge_full_design", "0\n")
    batteries = read_batteries(HostSystem(root=tmp_path))
    assert batteries[0].health_percent is None


def test_power_supply_derives_start_threshold_from_end(healthy_root: Path) -> None:
    host = HostSystem(root=healthy_root)
    write_charge_control_end_threshold(host, "BAT1", 60)
    batteries = read_batteries(host)
    assert batteries[0].charge_limit == 60
    assert batteries[0].charge_start == 50


def test_write_charge_control_end_threshold_validates_and_writes(healthy_root: Path) -> None:
    host = HostSystem(root=healthy_root)
    write_charge_control_end_threshold(host, "BAT1", 60)
    assert host.read_int("/sys/class/power_supply/BAT1/charge_control_end_threshold") == 60

    with pytest.raises(ValueError):
        write_charge_control_end_threshold(host, "../BAT1", 70)
    with pytest.raises(ValueError):
        write_charge_control_end_threshold(host, "BAT1", True)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        write_charge_control_end_threshold(host, "BAT1", 101)
    with pytest.raises(ValueError):
        write_charge_control_end_threshold(host, "BAT1", -1)
    with pytest.raises(BackendError):
        write_charge_control_end_threshold(host, "BAT9", 70)
