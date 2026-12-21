from __future__ import annotations

import asyncio
import threading
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from msi_test_helpers import make_dir, write_text
from msi_trivial_module import RecordingAuthorizer, TrivialModule

from msi_center.backends.ec_sys import EC_IO_PATH
from msi_center.backends.host import HostSystem
from msi_center.core.config import DaemonConfig
from msi_center.core.errors import (
    BackendError,
    NotAuthorizedError,
    UnavailableError,
    ValidationError,
)
from msi_center.core.models import FanCurveProfile
from msi_center.core.modules import DeviceContext, ModuleRegistry
from msi_center.core.service import DaemonService
from msi_center.core.snapshot import collect_snapshot
from msi_center.modules.fan_thermal import FanThermalModule

PROFILE = FanCurveProfile(
    mode_register=0x2C,
    auto_value=0x0D,
    manual_value=0x0C,
    curve_register=0x30,
    max_points=5,
    temp_min=30,
    temp_max=100,
    bios_versions=("E1585IMS.10A",),
)


def _io_path(root: Path) -> Path:
    return root / EC_IO_PATH.lstrip("/")


def _prepare_valid_root(root: Path) -> bytearray:
    write_text(root, "/sys/module/ec_sys/parameters/write_support", "Y\n")
    image = bytearray(256)
    image[0x2C] = 0x0D
    path = _io_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(bytes(image))
    return image


def _make_context(
    root: Path,
    *,
    enabled: bool = True,
    with_profile: bool = True,
    config: DaemonConfig | None = None,
    profile: FanCurveProfile | None = PROFILE,
) -> DeviceContext:
    host = HostSystem(root=root)
    snapshot = collect_snapshot(host)
    if with_profile and snapshot.board_profile is not None:
        snapshot = replace(
            snapshot,
            board_profile=replace(snapshot.board_profile, fan_curve=profile),
        )
    effective = config if config is not None else DaemonConfig(fan_curves_enabled=enabled)
    return DeviceContext(snapshot, host, config=effective)


def _probe(
    root: Path,
    *,
    enabled: bool = True,
    with_profile: bool = True,
    config: DaemonConfig | None = None,
    profile: FanCurveProfile | None = PROFILE,
) -> tuple[FanThermalModule, Any]:
    module = FanThermalModule()
    ctx = _make_context(
        root,
        enabled=enabled,
        with_profile=with_profile,
        config=config,
        profile=profile,
    )
    status = module.probe(ctx)
    return module, status


def test_fan_thermal_probe_reasons_and_default_disabled(healthy_root: Path) -> None:
    module, status = _probe(healthy_root, enabled=False)
    assert status.state == "unavailable"
    assert status.reason == "experimental_disabled"
    assert module.schema().specs == ()
    assert module.get_state()["risk_notice"]

    module, status = _probe(healthy_root, with_profile=False)
    assert status.reason == "fan_curve_profile_missing"

    module, status = _probe(healthy_root)
    assert status.reason == "ec_sys_not_loaded"

    write_text(healthy_root, "/sys/module/ec_sys/parameters/write_support", "N\n")
    module, status = _probe(healthy_root)
    assert status.reason == "ec_sys_write_support_disabled"

    write_text(healthy_root, "/sys/module/ec_sys/parameters/write_support", "Y\n")
    module, status = _probe(healthy_root)
    assert status.reason == "ec_sys_io_missing"

    make_dir(healthy_root, EC_IO_PATH)
    module, status = _probe(healthy_root)
    assert status.reason == "permission_denied"


def test_fan_thermal_probe_available_schema_capabilities_and_state(
    healthy_root: Path,
) -> None:
    _prepare_valid_root(healthy_root)
    module, status = _probe(healthy_root)
    assert status.state == "available"
    assert "fan_thermal.fan_curve" in status.capabilities
    assert status.capabilities["fan_thermal.fan_curve"]["mode"] == "auto"
    assert status.capabilities["fan_thermal.fan_curve"]["max_points"] == 5
    specs = {spec.key: spec for spec in module.schema().specs}
    assert set(specs) == {"mode", "curve"}
    assert specs["mode"].choices == ("auto", "custom")
    assert specs["mode"].risk == "experimental"
    assert specs["mode"].persist == "session_only"
    assert specs["curve"].kind == "curve"
    assert specs["curve"].risk == "experimental"
    assert specs["curve"].min_items == 2 and specs["curve"].max_items == 5
    assert specs["curve"].min_value == 30 and specs["curve"].max_value == 100
    state = module.get_state()
    assert state["available"] is True
    assert state["experimental"] is True
    assert "Experimental" in state["risk_notice"]
    assert state["warnings"] and any(
        "Experimental" in warning for warning in state["warnings"]
    )
    assert state["settings"]["mode"] == "auto"
    assert state["verification"] == "read_back"


def test_fan_thermal_apply_custom_curve_writes_profiled_bytes_and_auto_resets(
    healthy_root: Path,
) -> None:
    _prepare_valid_root(healthy_root)
    module, _ = _probe(healthy_root)
    curve = [[40, 30], [60, 70], [80, 100]]
    result = module.apply(
        {"mode": "custom", "curve": curve},
        options=__import__("msi_center.core.modules", fromlist=["ApplyOptions"]).ApplyOptions(),
    )
    assert result.applied == {"mode": "custom", "curve": curve}
    assert result.read_back == {"mode": "custom", "curve": curve}
    assert result.verification == "read_back"
    assert result.errors == ()
    assert any("Experimental" in warning for warning in result.warnings)
    image = _io_path(healthy_root).read_bytes()
    assert image[0x2C] == 0x0C
    assert list(image[0x30:0x3A]) == [40, 30, 60, 70, 80, 100, 80, 100, 80, 100]
    state = module.get_state()
    assert state["settings"] == {"mode": "custom", "curve": curve}
    assert module.export_profile() == {"mode": "custom", "curve": curve}

    # Curve-only patch implicitly selects custom mode.
    from msi_center.core.modules import ApplyOptions

    curve2 = [[35, 25], [75, 90]]
    implicit = module.apply({"curve": curve2}, ApplyOptions())
    assert implicit.applied == {"mode": "custom", "curve": curve2}
    image = _io_path(healthy_root).read_bytes()
    assert image[0x2C] == 0x0C
    assert list(image[0x30:0x3A]) == [35, 25, 75, 90, 75, 90, 75, 90, 75, 90]

    auto = module.apply({"mode": "auto"}, ApplyOptions())
    assert auto.applied == {"mode": "auto"}
    assert auto.read_back == {"mode": "auto"}
    assert _io_path(healthy_root).read_bytes()[0x2C] == 0x0D
    state = module.get_state()
    assert state["settings"]["mode"] == "auto"
    assert state["settings"]["curve"] == []
    assert module.export_profile() == {"mode": "auto"}


def test_fan_thermal_rejects_invalid_curves_before_any_ec_write(
    healthy_root: Path,
) -> None:
    _prepare_valid_root(healthy_root)
    module, _ = _probe(healthy_root)
    from msi_center.core.modules import ApplyOptions

    before = _io_path(healthy_root).read_bytes()
    bad_patches: list[dict[str, Any]] = [
        {},
        {"mode": "custom"},
        {"mode": "custom", "curve": [[40, 30]]},
        {"mode": "custom", "curve": [[40, 30], [40, 70]]},
        {"mode": "custom", "curve": [[60, 30], [40, 70]]},
        {"mode": "custom", "curve": [[40, 70], [60, 30]]},
        {"mode": "custom", "curve": [[20, 30], [60, 70]]},
        {"mode": "custom", "curve": [[40, 30], [110, 70]]},
        {"mode": "custom", "curve": [[40, 30], [60, 101]]},
        {"mode": "custom", "curve": [[30, 0], [40, 10], [50, 20], [60, 30], [70, 40], [80, 50]]},
        {"mode": "auto", "curve": [[40, 30], [60, 70]]},
        {"unknown": 1},
    ]
    for patch in bad_patches:
        with pytest.raises(ValidationError):
            module.apply(patch, ApplyOptions())
        assert _io_path(healthy_root).read_bytes() == before


def test_fan_thermal_readback_mismatch_and_partial_write_failure(
    healthy_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import msi_center.modules.fan_thermal.module as fan_module
    from msi_center.core.modules import ApplyOptions

    _prepare_valid_root(healthy_root)

    class NoOpBackend(fan_module.EcSysFanCurveBackend):
        def write_bytes(self, offset: int, data: bytes) -> None:
            return None

        def write_byte(self, offset: int, value: int) -> None:
            return None

    monkeypatch.setattr(fan_module, "EcSysFanCurveBackend", NoOpBackend)
    module, status = _probe(healthy_root)
    assert status.state == "available"
    mismatch = module.apply(
        {"mode": "custom", "curve": [[40, 30], [60, 70]]}, ApplyOptions()
    )
    assert mismatch.applied == {}
    assert mismatch.errors
    assert any("read-back mismatch" in error for error in mismatch.errors)

    _prepare_valid_root(healthy_root)

    class FailModeBackend(fan_module.EcSysFanCurveBackend):
        def write_byte(self, offset: int, value: int) -> None:
            raise BackendError("mode write failed")

    monkeypatch.setattr(fan_module, "EcSysFanCurveBackend", FailModeBackend)
    module2, status2 = _probe(healthy_root)
    assert status2.state == "available"
    failed = module2.apply(
        {"mode": "custom", "curve": [[40, 30], [60, 70]]}, ApplyOptions()
    )
    assert failed.applied == {}
    assert any("mode write failed" in error for error in failed.errors)


def test_fan_thermal_on_shutdown_reverts_manual_mode_once(
    healthy_root: Path,
) -> None:
    from msi_center.core.modules import ApplyOptions

    _prepare_valid_root(healthy_root)
    module, _ = _probe(healthy_root)
    # Already auto: no write/result needed.
    assert module.on_shutdown() is None

    module.apply({"mode": "custom", "curve": [[40, 30], [60, 70]]}, ApplyOptions())
    assert _io_path(healthy_root).read_bytes()[0x2C] == 0x0C
    reverted = module.on_shutdown()
    assert reverted is not None
    assert reverted.applied == {"mode": "auto"}
    assert _io_path(healthy_root).read_bytes()[0x2C] == 0x0D
    assert module.on_shutdown() is None


def test_service_shutdown_runs_on_shutdown_off_event_loop_thread(
    reference_root: Path,
) -> None:
    calls: list[int] = []

    class ShutdownModule(TrivialModule):
        def on_shutdown(self) -> None:
            calls.append(threading.get_ident())

    class BoomModule(TrivialModule):
        name = "boom"

        def on_shutdown(self) -> None:
            raise RuntimeError("shutdown failure must not prevent shutdown")

    service = DaemonService(
        host=HostSystem(root=reference_root),
        registry=ModuleRegistry([ShutdownModule(), BoomModule()]),
        authorizer=RecordingAuthorizer(),
    )

    async def scenario() -> int:
        await service.shutdown()
        return threading.get_ident()

    loop_thread = asyncio.run(scenario())
    assert calls and all(tid != loop_thread for tid in calls)


def test_fan_thermal_experimental_polkit_gate_and_unavailable_by_default(
    healthy_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import msi_center.core.snapshot as snapshot_module

    _prepare_valid_root(healthy_root)
    host = HostSystem(root=healthy_root)
    real_load = snapshot_module.load_board_profile

    def with_fan_curve(identity: Any) -> Any:
        profile = real_load(identity)
        if profile is None:
            return None
        return replace(profile, fan_curve=PROFILE)

    monkeypatch.setattr(snapshot_module, "load_board_profile", with_fan_curve)
    auth = RecordingAuthorizer()
    service = DaemonService(
        host=host,
        registry=ModuleRegistry([FanThermalModule()]),
        authorizer=auth,
        config=DaemonConfig(fan_curves_enabled=True),
    )
    assert service.list_modules()[0]["status"] == "available"
    result = asyncio.run(
        service.apply(
            "fan_thermal",
            {"mode": "custom", "curve": [[40, 30], [60, 70]]},
            None,
            ":1.42",
        )
    )
    assert result["applied"] == {"mode": "custom", "curve": [[40, 30], [60, 70]]}
    assert auth.calls == [("org.msicenter.experimental", ":1.42")]
    assert _io_path(healthy_root).read_bytes()[0x2C] == 0x0C

    denied_service = DaemonService(
        host=host,
        registry=ModuleRegistry([FanThermalModule()]),
        authorizer=RecordingAuthorizer(denied_actions={"org.msicenter.experimental"}),
        config=DaemonConfig(fan_curves_enabled=True),
    )
    safe_auto = asyncio.run(
        denied_service.apply(
            "fan_thermal",
            {"mode": "auto"},
            None,
            ":1.43",
        )
    )
    assert safe_auto["applied"] == {"mode": "auto"}
    assert _io_path(healthy_root).read_bytes()[0x2C] == 0x0D
    before = _io_path(healthy_root).read_bytes()
    with pytest.raises(NotAuthorizedError):
        asyncio.run(
            denied_service.apply(
                "fan_thermal",
                {"mode": "custom", "curve": [[40, 30], [60, 70]]},
                None,
                ":1.43b",
            )
        )
    assert _io_path(healthy_root).read_bytes() == before
    with pytest.raises(NotAuthorizedError):
        asyncio.run(
            denied_service.save_profile(
                "fan-profile",
                {
                    "modules": {
                        "fan_thermal": {
                            "mode": "custom",
                            "curve": [[40, 30], [60, 70]],
                        }
                    }
                },
                ":1.44",
            )
        )
    with pytest.raises(NotAuthorizedError):
        asyncio.run(
            denied_service.set_boot_restore(
                {
                    "profile": None,
                    "modules": {
                        "fan_thermal": {
                            "mode": "custom",
                            "curve": [[40, 30], [60, 70]],
                        }
                    },
                },
                ":1.45",
            )
        )

    # Default admin config leaves the experimental module unavailable.
    default_service = DaemonService(
        host=host,
        registry=ModuleRegistry([FanThermalModule()]),
        authorizer=RecordingAuthorizer(),
    )
    module_info = default_service.list_modules()[0]
    assert module_info["status"] == "unavailable"
    assert module_info["reason"] == "experimental_disabled"
    with pytest.raises(UnavailableError):
        asyncio.run(
            default_service.apply(
                "fan_thermal",
                {"mode": "auto"},
                None,
                ":1.46",
            )
        )


def test_reference_board_ships_no_fan_curve_profile_and_module_stays_unavailable(
    reference_root: Path,
) -> None:
    host = HostSystem(root=reference_root)
    snapshot = collect_snapshot(host)
    assert snapshot.board_profile is not None
    assert snapshot.board_profile.id == "MS-1585"
    assert snapshot.board_profile.fan_curve is None
    module, status = _probe(
        reference_root,
        with_profile=False,
        config=DaemonConfig(fan_curves_enabled=True),
    )
    assert status.state == "unavailable"
    assert status.reason == "fan_curve_profile_missing"
    from msi_center.core.modules import ApplyOptions

    with pytest.raises(UnavailableError):
        module.apply({"mode": "auto"}, ApplyOptions())


def test_fan_thermal_custom_from_custom_first_reverts_auto_on_curve_write_failure(
    healthy_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import msi_center.modules.fan_thermal.module as fan_module
    from msi_center.core.modules import ApplyOptions

    image = _prepare_valid_root(healthy_root)
    image[0x2C] = 0x0C  # already manual/custom before the failed apply
    image[0x30:0x3A] = bytes([10, 10, 10, 10, 10, 10, 10, 10, 10, 10])
    _io_path(healthy_root).write_bytes(bytes(image))

    base_backend = fan_module.EcSysFanCurveBackend

    class PartialFailCurveBackend(base_backend):
        def write_bytes(self, offset: int, data: bytes) -> None:
            if len(data) == 1:
                base_backend.write_bytes(self, offset, data)
                return
            base_backend.write_bytes(self, offset, data[:1])
            raise BackendError("curve EIO")

    monkeypatch.setattr(fan_module, "EcSysFanCurveBackend", PartialFailCurveBackend)
    module, status = _probe(healthy_root)
    assert status.state == "available"
    result = module.apply(
        {"mode": "custom", "curve": [[40, 30], [60, 70]]}, ApplyOptions()
    )
    assert result.applied == {}
    assert any("curve EIO" in error for error in result.errors)
    assert any("reverted to auto" in warning for warning in result.warnings)
    final_image = _io_path(healthy_root).read_bytes()
    assert final_image[0x2C] == 0x0D


def test_fan_thermal_curve_mismatch_from_custom_reverts_and_reports_curve_error(
    healthy_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import msi_center.modules.fan_thermal.module as fan_module
    from msi_center.core.modules import ApplyOptions

    image = _prepare_valid_root(healthy_root)
    image[0x2C] = 0x0C
    _io_path(healthy_root).write_bytes(bytes(image))

    base_backend = fan_module.EcSysFanCurveBackend

    class NoOpCurveBackend(base_backend):
        def write_bytes(self, offset: int, data: bytes) -> None:
            if len(data) == 1:
                base_backend.write_bytes(self, offset, data)
            return None

    monkeypatch.setattr(fan_module, "EcSysFanCurveBackend", NoOpCurveBackend)
    module, status = _probe(healthy_root)
    assert status.state == "available"
    result = module.apply(
        {"mode": "custom", "curve": [[40, 30], [60, 70]]}, ApplyOptions()
    )
    assert result.applied == {}
    assert any(
        error.startswith("fan_curve: read-back mismatch")
        for error in result.errors
    )
    assert not any(error.startswith("mode: read-back mismatch") for error in result.errors)
    assert any("reverted to auto" in warning for warning in result.warnings)
    assert _io_path(healthy_root).read_bytes()[0x2C] == 0x0D


def test_fan_thermal_shutdown_retains_revert_handle_after_failed_reprobe(
    healthy_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import msi_center.modules.fan_thermal.module as fan_module
    from msi_center.core.modules import ApplyOptions

    _prepare_valid_root(healthy_root)
    module, status = _probe(healthy_root)
    assert status.state == "available"
    module.apply({"mode": "custom", "curve": [[40, 30], [60, 70]]}, ApplyOptions())
    assert _io_path(healthy_root).read_bytes()[0x2C] == 0x0C

    original_read = fan_module.EcSysFanCurveBackend.read_byte
    original_write = fan_module.EcSysFanCurveBackend.write_byte

    def failing_read(self: Any, offset: int) -> int | None:
        return None

    def failing_write(self: Any, offset: int, value: int) -> None:
        raise BackendError("io unavailable")

    monkeypatch.setattr(fan_module.EcSysFanCurveBackend, "read_byte", failing_read)
    monkeypatch.setattr(fan_module.EcSysFanCurveBackend, "write_byte", failing_write)
    ctx = _make_context(healthy_root)
    dropped = module.probe(ctx)
    assert dropped.state == "unavailable"
    assert dropped.reason == "permission_denied"

    monkeypatch.setattr(fan_module.EcSysFanCurveBackend, "read_byte", original_read)
    monkeypatch.setattr(fan_module.EcSysFanCurveBackend, "write_byte", original_write)
    reverted = module.on_shutdown()
    assert reverted is not None
    assert reverted.applied == {"mode": "auto"}
    assert _io_path(healthy_root).read_bytes()[0x2C] == 0x0D
    assert module.on_shutdown() is None


def test_fan_thermal_shutdown_attempts_revert_even_if_readback_fails(
    healthy_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from msi_center.core.modules import ApplyOptions

    _prepare_valid_root(healthy_root)
    module, _ = _probe(healthy_root)
    module.apply({"mode": "custom", "curve": [[40, 30], [60, 70]]}, ApplyOptions())
    backend, profile = module._revert_handle  # type: ignore[misc]
    monkeypatch.setattr(backend, "read_byte", lambda offset: None)
    failed = module.on_shutdown()
    assert failed is not None
    assert failed.applied == {}
    assert failed.errors
    assert module._revert_handle is not None
    # Write actually happened before the failed verification.
    assert _io_path(healthy_root).read_bytes()[0x2C] == 0x0D
    monkeypatch.undo()
    retried = module.on_shutdown()
    assert retried is not None
    assert retried.applied == {"mode": "auto"}


def test_fan_thermal_state_decodes_ec_curve_and_reports_unknown_values(
    healthy_root: Path,
) -> None:
    image = _prepare_valid_root(healthy_root)
    image[0x2C] = 0x0C
    image[0x30:0x3A] = bytes([40, 30, 60, 70, 60, 70, 60, 70, 60, 70])
    _io_path(healthy_root).write_bytes(bytes(image))
    module, status = _probe(healthy_root)
    assert status.state == "available"
    state = module.get_state()
    assert state["settings"] == {
        "mode": "custom",
        "curve": [[40, 30], [60, 70]],
    }
    assert state["curve_known"] is True

    image[0x2C] = 0x99
    _io_path(healthy_root).write_bytes(bytes(image))
    unknown = module.get_state()
    assert unknown["settings"]["mode"] is None
    assert unknown["curve_known"] is False

    image[0x2C] = 0x0C
    image[0x30:0x3A] = bytes([40, 30, 0, 0, 0, 0, 0, 0, 0, 0])
    _io_path(healthy_root).write_bytes(bytes(image))
    corrupted = module.get_state()
    assert corrupted["settings"]["mode"] == "custom"
    assert corrupted["settings"]["curve"] == []
    assert corrupted["curve_known"] is False


def test_fan_thermal_curve_min_top_fan_firmware_and_profile_checks(
    healthy_root: Path,
) -> None:
    from msi_center.core.modules import ApplyOptions

    _prepare_valid_root(healthy_root)
    module, status = _probe(healthy_root)
    assert status.state == "available"
    before = _io_path(healthy_root).read_bytes()
    with pytest.raises(ValidationError):
        module.apply({"mode": "custom", "curve": [[30, 0], [100, 0]]}, ApplyOptions())
    assert _io_path(healthy_root).read_bytes() == before
    with pytest.raises(ValidationError):
        module.validate_settings({"curve": [[30, 0], [100, 0]]})

    # EC firmware allowlist match works; changing it reports firmware mismatch.
    profile_ec = replace(
        PROFILE, bios_versions=(), ec_fw_versions=("15A",)
    )
    module2, status2 = _probe(healthy_root, profile=profile_ec)
    assert status2.state == "available"
    write_text(healthy_root, "/sys/devices/platform/msi-ec/fw_version", "99B\n")
    module3, status3 = _probe(healthy_root, profile=profile_ec)
    assert status3.state == "unavailable"
    assert status3.reason == "fan_curve_firmware_mismatch"

    write_text(healthy_root, "/sys/class/dmi/id/bios_version", "OTHER-BIOS\n")
    module4, status4 = _probe(healthy_root)
    assert status4.state == "unavailable"
    assert status4.reason == "fan_curve_firmware_mismatch"

    invalid_profile = replace(PROFILE, max_points=1)
    module5, status5 = _probe(healthy_root, profile=invalid_profile)
    assert status5.state == "unavailable"
    assert status5.reason == "fan_curve_profile_invalid"


def test_fan_thermal_safe_auto_revert_uses_apply_polkit_action(
    healthy_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import msi_center.core.snapshot as snapshot_module

    _prepare_valid_root(healthy_root)
    host = HostSystem(root=healthy_root)
    real_load = snapshot_module.load_board_profile

    def with_fan_curve(identity: Any) -> Any:
        profile = real_load(identity)
        if profile is None:
            return None
        return replace(profile, fan_curve=PROFILE)

    monkeypatch.setattr(snapshot_module, "load_board_profile", with_fan_curve)
    auth = RecordingAuthorizer()
    service = DaemonService(
        host=host,
        registry=ModuleRegistry([FanThermalModule()]),
        authorizer=auth,
        config=DaemonConfig(fan_curves_enabled=True),
    )
    asyncio.run(
        service.apply(
            "fan_thermal",
            {"mode": "custom", "curve": [[40, 70], [60, 80]]},
            None,
            ":1.1",
        )
    )
    assert auth.calls == [("org.msicenter.experimental", ":1.1")]
    auth.calls.clear()
    reverted = asyncio.run(
        service.apply("fan_thermal", {"mode": "auto"}, None, ":1.2")
    )
    assert reverted["applied"] == {"mode": "auto"}
    assert auth.calls == [("org.msicenter.apply", ":1.2")]
    assert _io_path(healthy_root).read_bytes()[0x2C] == 0x0D

    denied = DaemonService(
        host=host,
        registry=ModuleRegistry([FanThermalModule()]),
        authorizer=RecordingAuthorizer(denied_actions={"org.msicenter.experimental"}),
        config=DaemonConfig(fan_curves_enabled=True),
    )
    auto_again = asyncio.run(
        denied.apply("fan_thermal", {"mode": "auto"}, None, ":1.3")
    )
    assert auto_again["applied"] == {"mode": "auto"}
    with pytest.raises(NotAuthorizedError):
        asyncio.run(
            denied.apply(
                "fan_thermal",
                {"mode": "custom", "curve": [[40, 70], [60, 85]]},
                None,
                ":1.4",
            )
        )


def test_daemon_main_calls_service_shutdown_in_finally() -> None:
    import inspect

    from msi_center.daemon import main as daemon_main

    source = inspect.getsource(daemon_main._run)
    assert "await service.shutdown()" in source
