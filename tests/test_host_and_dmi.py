from __future__ import annotations

from pathlib import Path

import pytest
from msi_test_helpers import add_dmi, write_text

from msi_center.backends.dmi import read_dmi
from msi_center.backends.host import HostSystem


def test_host_reads_files_under_root(tmp_path: Path) -> None:
    write_text(tmp_path, "/sys/example/value", "  42 \n")
    host = HostSystem(root=tmp_path)

    assert host.path("/sys/example/value") == tmp_path / "sys/example/value"
    assert host.read_text("/sys/example/value") == "42"
    assert host.read_int("/sys/example/value") == 42
    assert host.exists("/sys/example/value")
    assert host.is_dir("/sys/example")
    assert host.listdir("/sys/example") == ["value"]


def test_host_missing_and_invalid_values(tmp_path: Path) -> None:
    write_text(tmp_path, "/sys/not-an-int", "nope\n")
    host = HostSystem(root=tmp_path)

    assert host.read_text("/sys/missing") is None
    assert host.read_int("/sys/missing") is None
    assert host.read_int("/sys/not-an-int") is None
    assert host.listdir("/sys/missing") == []
    assert not host.exists("/sys/missing")


def test_host_from_env(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("MSI_CENTER_SYSFS_ROOT", str(tmp_path))
    assert HostSystem.from_env().root == tmp_path

    monkeypatch.delenv("MSI_CENTER_SYSFS_ROOT")
    assert HostSystem.from_env().root is None


def test_host_rejects_relative_paths(tmp_path: Path) -> None:
    host = HostSystem(root=tmp_path)
    try:
        host.path("relative/path")
    except ValueError:
        pass
    else:
        raise AssertionError("relative paths must not be accepted")


def test_host_rejects_parent_traversal(tmp_path: Path) -> None:
    host = HostSystem(root=tmp_path)
    with pytest.raises(ValueError):
        host.path("/sys/../etc/passwd")
    with pytest.raises(ValueError):
        host.read_text("/sys/../../etc/passwd")


def test_dmi_reads_only_allowlisted_fields(reference_root: Path) -> None:
    identity = read_dmi(HostSystem(root=reference_root))

    assert identity.sys_vendor == "Micro-Star International Co., Ltd."
    assert identity.product_name == "Katana 15 B12VGK"
    assert identity.product_version == "REV:1.0"
    assert identity.board_name == "MS-1585"
    assert identity.bios_version == "E1585IMS.10A"
    assert not hasattr(identity, "board_serial")
    assert not hasattr(identity, "product_uuid")
    assert "TOPSECRET" not in repr(identity)


def test_dmi_missing_fields_are_none(tmp_path: Path) -> None:
    add_dmi(tmp_path, {"board_name": ""})
    identity = read_dmi(HostSystem(root=tmp_path))
    assert identity.board_name is None
    assert identity.product_name == "Katana 15 B12VGK"
