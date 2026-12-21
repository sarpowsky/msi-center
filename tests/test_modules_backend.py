from __future__ import annotations

from pathlib import Path

from msi_test_helpers import KERNEL_RELEASE, make_dir, write_text

from msi_center.backends.host import HostSystem
from msi_center.backends.modules import (
    ModuleFile,
    find_module_file,
    is_module_loaded,
    modules_load_names,
    read_module_version,
)


def test_module_loaded_from_proc_modules_or_sys_module(tmp_path: Path) -> None:
    write_text(tmp_path, "/proc/modules", "msi_wmi 20480 0 - Live 0x0\necsys 1 0 - Live 0x0\n")
    host = HostSystem(root=tmp_path)
    assert is_module_loaded(host, "msi_wmi")
    assert is_module_loaded(host, "msi-wmi")
    assert not is_module_loaded(host, "msi_ec")

    make_dir(tmp_path, "/sys/module/msi_ec")
    assert is_module_loaded(host, "msi-ec")


def test_modules_load_names_parses_all_config_dirs_and_comments(tmp_path: Path) -> None:
    write_text(
        tmp_path,
        "/etc/modules-load.d/msi-ec.conf",
        "# comment\n\nmsi-ec\n  ec_sys  \n",
    )
    write_text(tmp_path, "/usr/lib/modules-load.d/other.conf", "i2c-dev\n")
    write_text(tmp_path, "/etc/modules-load.d/ignored.txt", "not-loaded\n")
    host = HostSystem(root=tmp_path)

    names = modules_load_names(host)
    assert "msi_ec" in names
    assert "ec_sys" in names
    assert "i2c_dev" in names
    assert "not-loaded" not in names


def test_find_module_file_prefers_dkms_and_finds_in_tree(tmp_path: Path) -> None:
    host = HostSystem(root=tmp_path)
    assert find_module_file(host, "msi-ec", KERNEL_RELEASE) is None

    in_tree = f"/lib/modules/{KERNEL_RELEASE}/kernel/drivers/platform/x86/msi-ec.ko.zst"
    write_text(tmp_path, in_tree, "")
    found = find_module_file(host, "msi_ec", KERNEL_RELEASE)
    assert found == ModuleFile(logical_path=in_tree, source="in_tree")

    dkms = f"/lib/modules/{KERNEL_RELEASE}/updates/dkms/msi-ec.ko.zst"
    write_text(tmp_path, dkms, "")
    found = find_module_file(host, "msi-ec", KERNEL_RELEASE)
    assert found == ModuleFile(logical_path=dkms, source="dkms")


def test_read_module_version_from_sysfs_and_empty_file(tmp_path: Path) -> None:
    host = HostSystem(root=tmp_path)
    module_file = ModuleFile(
        logical_path=f"/lib/modules/{KERNEL_RELEASE}/updates/dkms/msi-ec.ko.zst",
        source="dkms",
    )
    write_text(tmp_path, module_file.logical_path, "")
    assert read_module_version(host, "msi-ec", module_file) is None

    write_text(tmp_path, "/sys/module/msi_ec/version", "0.12\n")
    assert read_module_version(host, "msi-ec", module_file) == "0.12"


def test_find_module_file_supports_usr_lib_updates_and_underscore_names(tmp_path: Path) -> None:
    host = HostSystem(root=tmp_path)
    path = f"/usr/lib/modules/{KERNEL_RELEASE}/updates/msi_ec.ko.zst"
    write_text(tmp_path, path, "")
    found = find_module_file(host, "msi-ec", KERNEL_RELEASE)
    assert found == ModuleFile(logical_path=path, source="updates")


def test_find_module_file_rejects_unsafe_kernel_release(tmp_path: Path) -> None:
    host = HostSystem(root=tmp_path)
    assert find_module_file(host, "msi-ec", "../../../etc") is None
    assert find_module_file(host, "msi-ec", "a/b") is None


def test_read_module_version_uses_injected_modinfo_runner(tmp_path: Path) -> None:
    host = HostSystem(root=tmp_path)
    module_file = ModuleFile(
        logical_path=f"/lib/modules/{KERNEL_RELEASE}/updates/dkms/msi-ec.ko.zst",
        source="dkms",
    )
    write_text(tmp_path, module_file.logical_path, "module-bytes")
    calls: list[list[str]] = []

    def runner(argv: list[str]) -> str:
        calls.append(argv)
        return "0.12\n"

    assert read_module_version(host, "msi-ec", module_file, modinfo_runner=runner) == "0.12"
    assert calls and calls[0][-1].endswith("msi-ec.ko.zst")
    # Default path must never invoke host modinfo when running against a fake root.
    assert read_module_version(host, "msi-ec", module_file) is None
