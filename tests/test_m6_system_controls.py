from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from msi_test_helpers import write_text

from msi_center.backends.host import HostSystem
from msi_center.backends.msi_ec import MSI_EC_BASE
from msi_center.core.errors import UnavailableError, ValidationError
from msi_center.core.modules import ApplyOptions, DeviceContext
from msi_center.core.snapshot import collect_snapshot
from msi_center.modules.system_controls import SystemControlsModule

_LED_BASE = "/sys/class/leds/msiacpi::kbd_backlight"


def _probe(
    root: Path,
) -> tuple[SystemControlsModule, Any]:
    module = SystemControlsModule()
    snapshot = collect_snapshot(HostSystem(root=root))
    status = module.probe(DeviceContext(snapshot, HostSystem(root=root)))
    return module, status


def _add_full_controls(root: Path) -> None:
    write_text(root, f"{MSI_EC_BASE}/webcam_block", "off\n")
    write_text(root, f"{MSI_EC_BASE}/win_key", "right\n")
    write_text(root, f"{MSI_EC_BASE}/usb_power_share", "off\n")
    write_text(root, f"{_LED_BASE}/brightness", "2\n")
    write_text(root, f"{_LED_BASE}/max_brightness", "3\n")


def test_probe_exposes_available_msi_ec_controls_on_healthy_root(healthy_root: Path) -> None:
    module, status = _probe(healthy_root)
    assert status.state == "available"
    assert set(status.capabilities) == {
        "system_controls.webcam",
        "system_controls.fn_key",
    }
    assert [spec.key for spec in module.schema().specs] == ["webcam", "fn_key"]
    state = module.get_state()
    assert state["available"] is True
    assert state["verification"] == "read_back"
    assert state["settings"] == {"webcam": True, "fn_key": "left"}


def test_probe_exposes_all_controls_when_present(healthy_root: Path) -> None:
    _add_full_controls(healthy_root)
    module, status = _probe(healthy_root)
    assert status.state == "available"
    assert set(status.capabilities) == {
        "system_controls.webcam",
        "system_controls.webcam_block",
        "system_controls.fn_key",
        "system_controls.win_key",
        "system_controls.usb_power_share",
        "system_controls.keyboard_backlight",
    }
    assert [spec.key for spec in module.schema().specs] == [
        "webcam",
        "webcam_block",
        "fn_key",
        "win_key",
        "usb_power_share",
        "keyboard_backlight",
    ]
    backlight = module.schema().spec("keyboard_backlight")
    assert backlight is not None
    assert backlight.min_value == 0 and backlight.max_value == 3
    state = module.get_state()
    assert state["settings"] == {
        "webcam": True,
        "webcam_block": False,
        "fn_key": "left",
        "win_key": "right",
        "usb_power_share": False,
        "keyboard_backlight": 2,
    }


def test_reference_root_without_leds_is_unavailable_and_synthetic_led_only_root_works(
    reference_root: Path, tmp_path: Path
) -> None:
    module, status = _probe(reference_root)
    assert status.state == "unavailable"
    assert status.reason == "msi_ec_unsupported_firmware"
    assert module.schema().specs == ()
    with pytest.raises(UnavailableError):
        module.apply({"keyboard_backlight": 1}, ApplyOptions())

    write_text(tmp_path, f"{_LED_BASE}/brightness", "2\n")
    write_text(tmp_path, f"{_LED_BASE}/max_brightness", "3\n")
    led_only, led_status = _probe(tmp_path)
    assert led_status.state == "available"
    assert set(led_status.capabilities) == {"system_controls.keyboard_backlight"}
    assert [spec.key for spec in led_only.schema().specs] == ["keyboard_backlight"]
    state = led_only.get_state()
    assert state["settings"] == {"keyboard_backlight": 2}
    assert state["warnings"]
    assert any("msi_ec" in warning or "msi-ec" in warning for warning in state["warnings"])


def test_unavailable_reasons_without_msi_ec_and_leds(healthy_root: Path) -> None:
    (healthy_root / "sys/devices/platform/msi-ec").rename(
        healthy_root / "msi-ec-moved"
    )
    # Prevent fallback from another msi-ec-like dir; no LEDs exist on healthy root.
    module, status = _probe(healthy_root)
    assert status.state == "unavailable"
    assert status.reason == "msi_ec_no_device"
    assert module.schema().specs == ()
    with pytest.raises(UnavailableError):
        module.apply({"webcam": False}, ApplyOptions())

    # If all relevant attribute files exist but are unreadable directories, report permission.
    (healthy_root / "msi-ec-moved").rename(
        healthy_root / "sys/devices/platform/msi-ec"
    )
    base = healthy_root / MSI_EC_BASE.lstrip("/")
    for name in ("webcam", "webcam_block", "usb_power_share", "fn_key", "win_key"):
        target = base / name
        target.unlink(missing_ok=True)
        target.mkdir()
    module2, status2 = _probe(healthy_root)
    assert status2.state == "unavailable"
    assert status2.reason == "permission_denied"


def test_apply_writes_reads_back_and_validates_patch(healthy_root: Path) -> None:
    _add_full_controls(healthy_root)
    module, _ = _probe(healthy_root)
    result = module.apply(
        {
            "webcam": False,
            "webcam_block": True,
            "fn_key": "right",
            "win_key": "left",
            "usb_power_share": True,
            "keyboard_backlight": 3,
        },
        ApplyOptions(),
    )
    assert result.applied == {
        "webcam": False,
        "webcam_block": True,
        "fn_key": "right",
        "win_key": "left",
        "usb_power_share": True,
        "keyboard_backlight": 3,
    }
    assert result.read_back == result.applied
    assert result.verification == "read_back"
    assert result.errors == ()
    base = healthy_root / MSI_EC_BASE.lstrip("/")
    assert (base / "webcam").read_text().strip() == "off"
    assert (base / "webcam_block").read_text().strip() == "on"
    assert (base / "fn_key").read_text().strip() == "right"
    assert (base / "win_key").read_text().strip() == "left"
    assert (base / "usb_power_share").read_text().strip() == "on"
    assert (
        healthy_root / "sys/class/leds/msiacpi::kbd_backlight/brightness"
    ).read_text().strip() == "3"
    assert module.get_state()["settings"]["fn_key"] == "right"

    for bad in (
        {"webcam": 1},
        {"fn_key": "middle"},
        {"keyboard_backlight": 4},
        {"keyboard_backlight": True},
        {"fn_key": "left", "win_key": "left"},
        {"unknown": 1},
        {},
    ):
        with pytest.raises(ValidationError):
            module.apply(bad, ApplyOptions())  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        module.validate_settings({"fn_key": "right", "win_key": "right"})


def test_apply_readback_mismatch_and_partial_failure(healthy_root: Path) -> None:
    class CoercingHost(HostSystem):
        def write_text(self, absolute: str, content: str) -> None:
            if absolute.endswith("/fn_key"):
                super().write_text(absolute, "left\n")
            else:
                super().write_text(absolute, content)

    module = SystemControlsModule()
    snapshot = collect_snapshot(HostSystem(root=healthy_root))
    status = module.probe(DeviceContext(snapshot, HostSystem(root=healthy_root)))
    assert status.state == "available"
    # Re-probe with coercing host to exercise mismatch.
    module2 = SystemControlsModule()
    coercing = CoercingHost(root=healthy_root)
    snapshot2 = collect_snapshot(coercing)
    module2.probe(DeviceContext(snapshot2, coercing))
    mismatch = module2.apply({"fn_key": "right"}, ApplyOptions())
    assert mismatch.applied == {}
    assert mismatch.read_back == {"fn_key": "left"}
    assert any("read-back mismatch" in error for error in mismatch.errors)

    module3, _ = _probe(healthy_root)
    (healthy_root / f"{MSI_EC_BASE.lstrip('/')}/webcam").unlink()
    partial = module3.apply({"webcam": False, "fn_key": "left"}, ApplyOptions())
    assert "webcam" in partial.errors[0]
    assert partial.applied == {"fn_key": "left"}
    assert partial.read_back["webcam"] is None


def test_profile_export_on_profile_and_boot_restore(healthy_root: Path) -> None:
    module, _ = _probe(healthy_root)
    assert module.export_profile() == {"webcam": True, "fn_key": "left"}
    on_profile = module.on_profile({"webcam": False}, ApplyOptions())
    assert on_profile.applied == {"webcam": False}
    assert module.export_profile() == {"webcam": False, "fn_key": "left"}
    restored = module.on_boot_restore({"fn_key": "right"})
    assert restored.applied == {"fn_key": "right"}
    assert module.get_state()["settings"] == {"webcam": False, "fn_key": "right"}


def test_service_rejects_same_fn_and_win_side_profile_before_auth(
    healthy_root: Path,
) -> None:
    import asyncio

    from msi_trivial_module import RecordingAuthorizer

    from msi_center.core.modules import ModuleRegistry
    from msi_center.core.service import DaemonService

    _add_full_controls(healthy_root)
    auth = RecordingAuthorizer()
    service = DaemonService(
        host=HostSystem(root=healthy_root),
        registry=ModuleRegistry([SystemControlsModule()]),
        authorizer=auth,
    )
    with pytest.raises(ValidationError):
        asyncio.run(
            service.save_profile(
                "contradictory",
                {
                    "modules": {
                        "system_controls": {
                            "fn_key": "left",
                            "win_key": "left",
                        }
                    }
                },
                ":1.1",
            )
        )
    assert auth.calls == []
