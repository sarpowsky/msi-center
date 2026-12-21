from __future__ import annotations

from pathlib import Path

from msi_test_helpers import KERNEL_RELEASE, write_text

from msi_center.backends.ec_sys import probe_ec_sys
from msi_center.backends.host import HostSystem
from msi_center.backends.msi_ec import probe_msi_ec


def test_probe_msi_ec_on_reference_katana_is_rejected_inferred(reference_root: Path) -> None:
    host = HostSystem(root=reference_root)
    info = probe_msi_ec(host, KERNEL_RELEASE)

    assert info.loaded is False
    assert info.listed_in_modules_load is True
    assert info.platform_device_present is False
    assert info.module_file is not None
    assert info.module_file.logical_path == (
        f"/lib/modules/{KERNEL_RELEASE}/updates/dkms/msi-ec.ko.zst"
    )
    assert info.module_file.source == "dkms"
    assert info.module_version is None
    assert info.attributes == {}
    assert info.cpu_temperature_c is None
    assert info.cpu_fan_speed is None
    assert info.gpu_temperature_c is None
    assert info.gpu_fan_speed is None


def test_probe_msi_ec_on_healthy_root_reads_attributes_and_readings(healthy_root: Path) -> None:
    host = HostSystem(root=healthy_root)
    info = probe_msi_ec(host, KERNEL_RELEASE)

    assert info.loaded is True
    assert info.listed_in_modules_load is True
    assert info.platform_device_present is True
    assert info.module_version == "0.12"
    assert info.module_file is not None
    assert info.module_file.source == "dkms"
    assert info.attributes["shift_mode"] == "comfort"
    assert info.attributes["available_shift_modes"] == "eco\ncomfort\nsport\nturbo"
    assert info.attributes["cooler_boost"] == "off"
    assert info.attributes["fw_version"] == "15A"
    assert info.cpu_temperature_c == 50
    assert info.cpu_fan_speed == 35
    assert info.gpu_temperature_c == 45
    assert info.gpu_fan_speed == 30


def test_probe_ec_sys_detects_runtime_write_support(reference_root: Path) -> None:
    info = probe_ec_sys(HostSystem(root=reference_root))
    assert info.loaded is True
    assert info.write_support is True
    assert info.write_support_configured is True


def test_probe_ec_sys_clean_and_configured_only(tmp_path: Path) -> None:
    host = HostSystem(root=tmp_path)
    clean = probe_ec_sys(host)
    assert clean.loaded is False
    assert clean.write_support is None
    assert clean.write_support_configured is False

    write_text(tmp_path, "/etc/modprobe.d/isw-ec_sys.conf", "# options ec_sys write_support=1\n")
    write_text(
        tmp_path,
        "/etc/modprobe.d/ec.conf",
        "options ec_sys write_support=0\noptions ec_sys write_support=1\n",
    )
    configured = probe_ec_sys(host)
    assert configured.loaded is False
    assert configured.write_support is None
    assert configured.write_support_configured is True

    write_text(tmp_path, "/sys/module/ec_sys/parameters/write_support", "N\n")
    disabled = probe_ec_sys(host)
    assert disabled.write_support is False


def test_probe_ec_sys_modprobe_precedence_aliases_and_paths(tmp_path: Path) -> None:
    host = HostSystem(root=tmp_path)
    usr_file = "/usr/lib/modprobe.d/isw.conf"
    etc_file = "/etc/modprobe.d/isw.conf"
    write_text(tmp_path, usr_file, "options ec-sys write_support=1\n")
    info = probe_ec_sys(host)
    assert info.write_support_configured is True
    assert info.write_support_config_files == (usr_file,)

    # A same-named file in /etc/modprobe.d shadows the /usr/lib one.
    write_text(tmp_path, etc_file, "options ec_sys write_support=0\n")
    info = probe_ec_sys(host)
    assert info.write_support_configured is False
    assert info.write_support_config_files == ()

    # Later lexical file wins and is reported as the effective source.
    later_file = "/etc/modprobe.d/zz-other.conf"
    write_text(tmp_path, later_file, "options ec_sys write_support=1\n")
    info = probe_ec_sys(host)
    assert info.write_support_configured is True
    assert info.write_support_config_files == (later_file,)
