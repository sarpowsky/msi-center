from __future__ import annotations

from pathlib import Path

import pytest
from msi_test_helpers import KERNEL_RELEASE, make_dir, write_text

from msi_center.backends.host import HostSystem
from msi_center.backends.msi_ec import MSI_EC_BASE
from msi_center.core.errors import UnavailableError, ValidationError
from msi_center.core.modules import ApplyOptions, DeviceContext, ModuleStatus
from msi_center.core.snapshot import collect_snapshot
from msi_center.modules.performance import PerformanceModule


def _probe(root: Path) -> tuple[PerformanceModule, ModuleStatus]:
    host = HostSystem(root=root)
    snapshot = collect_snapshot(host)
    module = PerformanceModule()
    status = module.probe(DeviceContext(snapshot, host))
    return module, status


def test_probe_exposes_runtime_modes_and_capabilities(healthy_root: Path) -> None:
    module, status = _probe(healthy_root)
    assert status.state == "available"
    assert status.reason is None
    assert set(status.capabilities) == {
        "performance.shift_mode",
        "performance.fan_mode",
        "performance.cooler_boost",
    }
    shift_cap = status.capabilities["performance.shift_mode"]
    assert shift_cap["choices"] == ["eco", "comfort", "sport", "turbo"]
    assert shift_cap["current"] == "comfort"
    assert shift_cap["source"] == f"{MSI_EC_BASE}/shift_mode"
    assert status.capabilities["performance.cooler_boost"]["current"] is False

    schema = module.schema()
    assert [spec.key for spec in schema.specs] == ["shift_mode", "fan_mode", "cooler_boost"]
    shift_spec = schema.spec("shift_mode")
    assert shift_spec is not None
    assert shift_spec.kind == "enum"
    assert shift_spec.choices == ("eco", "comfort", "sport", "turbo")
    assert shift_spec.persist == "daemon"
    cooler_spec = schema.spec("cooler_boost")
    assert cooler_spec is not None
    assert cooler_spec.kind == "bool"

    assert module.get_state() == {
        "available": True,
        "reason": None,
        "settings": {"shift_mode": "comfort", "fan_mode": "auto", "cooler_boost": False},
        "verification": "read_back",
    }


def test_probe_reflects_changed_runtime_choices_not_hardcoded(healthy_root: Path) -> None:
    write_text(healthy_root, f"{MSI_EC_BASE}/available_shift_modes", "eco\nturbo\n")
    write_text(healthy_root, f"{MSI_EC_BASE}/shift_mode", "turbo")
    module, _ = _probe(healthy_root)
    schema = module.schema()
    shift_spec = schema.spec("shift_mode")
    assert shift_spec is not None
    assert shift_spec.choices == ("eco", "turbo")
    assert module.get_state()["settings"]["shift_mode"] == "turbo"


def test_probe_partial_msi_ec_exposes_only_present_capabilities(healthy_root: Path) -> None:
    base = healthy_root / MSI_EC_BASE.lstrip("/")
    for name in (
        "available_fan_modes",
        "fan_mode",
        "cooler_boost",
        "available_shift_modes",
    ):
        (base / name).unlink()
    module, status = _probe(healthy_root)
    assert status.state == "unavailable"
    assert status.reason == "msi_ec_attributes_missing"

    write_text(healthy_root, f"{MSI_EC_BASE}/available_shift_modes", "eco\ncomfort\nsport\n")
    module, status = _probe(healthy_root)
    assert status.state == "available"
    assert list(status.capabilities) == ["performance.shift_mode"]
    assert [spec.key for spec in module.schema().specs] == ["shift_mode"]
    assert module.get_state()["settings"] == {"shift_mode": "comfort"}


def test_probe_maps_unavailable_reasons(reference_root: Path, tmp_path: Path) -> None:
    _module, status = _probe(reference_root)
    assert status.state == "unavailable"
    assert status.reason == "msi_ec_unsupported_firmware"

    empty = tmp_path / "empty"
    empty.mkdir()
    _module, status = _probe(empty)
    assert status.reason == "msi_ec_missing"

    installed = tmp_path / "installed"
    write_text(installed, "/proc/sys/kernel/osrelease", f"{KERNEL_RELEASE}\n")
    write_text(
        installed,
        f"/lib/modules/{KERNEL_RELEASE}/updates/dkms/msi-ec.ko.zst",
        "",
    )
    _module, status = _probe(installed)
    assert status.reason == "msi_ec_not_loaded"

    loaded = tmp_path / "loaded"
    write_text(loaded, "/proc/modules", "msi_ec 20480 0 - Live 0x0\n")
    make_dir(loaded, "/sys/module/msi_ec")
    _module, status = _probe(loaded)
    assert status.reason == "msi_ec_no_device"

    no_attrs = tmp_path / "no_attrs"
    write_text(no_attrs, "/proc/modules", "msi_ec 20480 0 - Live 0x0\n")
    make_dir(no_attrs, "/sys/module/msi_ec")
    make_dir(no_attrs, MSI_EC_BASE)
    _module, status = _probe(no_attrs)
    assert status.reason == "msi_ec_attributes_missing"


def test_probe_reports_permission_denied_when_attributes_unreadable(healthy_root: Path) -> None:
    base = healthy_root / MSI_EC_BASE.lstrip("/")
    for name in (
        "available_shift_modes",
        "shift_mode",
        "available_fan_modes",
        "fan_mode",
        "cooler_boost",
        "super_battery",
        "webcam",
        "fn_key",
        "win_key",
        "fw_version",
        "fw_release_date",
    ):
        target = base / name
        target.unlink(missing_ok=True)
        target.mkdir()
    module, status = _probe(healthy_root)
    assert status.state == "unavailable"
    assert status.reason == "permission_denied"
    assert module.get_state()["available"] is False
    assert module.get_state()["reason"] == "permission_denied"


def test_probe_reports_permission_denied_when_only_unrelated_attributes_readable(
    healthy_root: Path,
) -> None:
    base = healthy_root / MSI_EC_BASE.lstrip("/")
    for name in (
        "available_shift_modes",
        "shift_mode",
        "available_fan_modes",
        "fan_mode",
        "cooler_boost",
    ):
        target = base / name
        target.unlink()
        target.mkdir()
    module, status = _probe(healthy_root)
    assert status.state == "unavailable"
    assert status.reason == "permission_denied"
    assert module.get_state()["reason"] == "permission_denied"


def test_probe_does_not_expose_mode_without_current_attribute(healthy_root: Path) -> None:
    base = healthy_root / MSI_EC_BASE.lstrip("/")
    (base / "shift_mode").unlink()
    module, status = _probe(healthy_root)
    assert status.state == "available"
    assert "performance.shift_mode" not in status.capabilities
    assert "shift_mode" not in [spec.key for spec in module.schema().specs]


def test_apply_writes_reads_back_and_validates(healthy_root: Path) -> None:
    module, _ = _probe(healthy_root)
    result = module.apply(
        {"shift_mode": "sport", "fan_mode": "advanced", "cooler_boost": True},
        ApplyOptions(),
    )
    assert result.verification == "read_back"
    assert result.applied == {
        "shift_mode": "sport",
        "fan_mode": "advanced",
        "cooler_boost": True,
    }
    assert result.read_back == {
        "shift_mode": "sport",
        "fan_mode": "advanced",
        "cooler_boost": True,
    }
    assert result.errors == ()
    assert result.warnings == ()
    base = healthy_root / MSI_EC_BASE.lstrip("/")
    assert (base / "shift_mode").read_text().strip() == "sport"
    assert (base / "fan_mode").read_text().strip() == "advanced"
    assert (base / "cooler_boost").read_text().strip() == "on"
    assert module.get_state()["settings"] == {
        "shift_mode": "sport",
        "fan_mode": "advanced",
        "cooler_boost": True,
    }

    before = (base / "shift_mode").read_text()
    for patch in (
        {"shift_mode": "not-a-mode"},
        {"cooler_boost": "yes"},
        {"unknown": 1},
        {},
    ):
        with pytest.raises(ValidationError):
            module.apply(patch, ApplyOptions())
    assert (base / "shift_mode").read_text() == before


def test_apply_rejects_value_not_in_runtime_choices_at_apply_time(healthy_root: Path) -> None:
    module, _ = _probe(healthy_root)
    write_text(healthy_root, f"{MSI_EC_BASE}/available_shift_modes", "eco\nsport\n")
    base = healthy_root / MSI_EC_BASE.lstrip("/")
    assert (base / "shift_mode").read_text().strip() == "comfort"
    with pytest.raises(ValidationError, match="shift_mode"):
        module.apply({"shift_mode": "turbo"}, ApplyOptions())
    assert (base / "shift_mode").read_text().strip() == "comfort"


def test_apply_readback_mismatch_reports_error(healthy_root: Path) -> None:
    class CoercingHost(HostSystem):
        def write_text(self, absolute: str, content: str) -> None:
            if absolute.endswith("/shift_mode"):
                super().write_text(absolute, "comfort\n")
            else:
                super().write_text(absolute, content)

    host = CoercingHost(root=healthy_root)
    module = PerformanceModule()
    module.probe(DeviceContext(collect_snapshot(host), host))
    result = module.apply({"shift_mode": "sport"}, ApplyOptions())
    assert result.applied == {}
    assert result.read_back == {"shift_mode": "comfort"}
    assert result.verification == "read_back"
    assert any("shift_mode" in error and "mismatch" in error for error in result.errors)


def test_apply_partial_write_failure_is_explicit(healthy_root: Path) -> None:
    base = healthy_root / MSI_EC_BASE.lstrip("/")
    module, _ = _probe(healthy_root)
    (base / "cooler_boost").unlink()
    (base / "cooler_boost").mkdir()
    result = module.apply({"shift_mode": "eco", "cooler_boost": True}, ApplyOptions())
    assert result.applied == {"shift_mode": "eco"}
    assert result.errors
    assert any("cooler_boost" in error for error in result.errors)
    assert result.read_back["shift_mode"] == "eco"


def test_apply_warns_when_super_battery_active_with_shift_mode(healthy_root: Path) -> None:
    write_text(healthy_root, f"{MSI_EC_BASE}/super_battery", "on\n")
    module, _ = _probe(healthy_root)
    result = module.apply({"shift_mode": "turbo"}, ApplyOptions())
    assert result.applied == {"shift_mode": "turbo"}
    assert any("super_battery" in warning for warning in result.warnings)
    other = module.apply({"cooler_boost": True}, ApplyOptions())
    assert other.warnings == ()


def test_unavailable_module_rejects_apply_and_profile_export(reference_root: Path) -> None:
    module, _ = _probe(reference_root)
    with pytest.raises(UnavailableError):
        module.apply({"shift_mode": "eco"}, ApplyOptions())
    with pytest.raises(UnavailableError):
        module.on_boot_restore({"shift_mode": "eco"})
    assert module.export_profile() == {}


def test_profile_and_boot_restore_apply_readback(healthy_root: Path) -> None:
    module, _ = _probe(healthy_root)
    assert module.export_profile() == {
        "shift_mode": "comfort",
        "fan_mode": "auto",
        "cooler_boost": False,
    }
    profile_result = module.on_profile({"shift_mode": "eco"}, ApplyOptions())
    assert profile_result.applied == {"shift_mode": "eco"}
    restore_result = module.on_boot_restore({"fan_mode": "silent"})
    assert restore_result.applied == {"fan_mode": "silent"}
    assert module.get_state()["settings"]["fan_mode"] == "silent"
