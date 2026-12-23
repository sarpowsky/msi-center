from __future__ import annotations

import os
from pathlib import Path
from typing import Any

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from msi_center.clients.gui.bridge import BridgeModuleController, DaemonGuiBridge
from msi_center.core.config import DaemonConfig
from msi_center.modules.fan_thermal import FanThermalModule
from msi_center.modules.system_controls import SystemControlsModule


def test_bridge_controller_supports_experimental_and_controls_modules(
    private_bus: str,
    healthy_root: Path,
    daemon_thread_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dataclasses import replace

    from msi_test_helpers import write_text

    import msi_center.core.snapshot as snapshot_module
    from msi_center.core.models import FanCurveProfile

    real_load = snapshot_module.load_board_profile

    def with_fan_curve(identity: Any) -> Any:
        profile = real_load(identity)
        if profile is None:
            return None
        return replace(
            profile,
            fan_curve=FanCurveProfile(
                mode_register=0x2C,
                auto_value=0x0D,
                manual_value=0x0C,
                curve_register=0x30,
                max_points=5,
                bios_versions=("E1585IMS.10A",),
            ),
        )

    monkeypatch.setattr(snapshot_module, "load_board_profile", with_fan_curve)
    write_text(healthy_root, "/sys/module/ec_sys/parameters/write_support", "Y\n")
    image = bytearray(256)
    image[0x2C] = 0x0D
    io_path = healthy_root / "sys/kernel/debug/ec/ec0/io"
    io_path.parent.mkdir(parents=True, exist_ok=True)
    io_path.write_bytes(bytes(image))

    daemon_thread_factory(
        healthy_root,
        modules=[SystemControlsModule(), FanThermalModule()],
        config=DaemonConfig(fan_curves_enabled=True),
    )
    bridge = DaemonGuiBridge(bus_address=private_bus)
    bridge.start()
    try:
        controls = BridgeModuleController(bridge, "system_controls")
        result = controls.apply({"webcam": False}, False).result(timeout=5)
        assert result["result"]["applied"] == {"webcam": False}
        assert result["state"]["settings"]["webcam"] is False

        fan = BridgeModuleController(bridge, "fan_thermal")
        state = fan.refresh().result(timeout=5)
        assert state["experimental"] is True
        applied = fan.apply(
            {"mode": "custom", "curve": [[40, 30], [60, 70]]}, False
        ).result(timeout=5)
        assert applied["result"]["applied"] == {
            "mode": "custom",
            "curve": [[40, 30], [60, 70]],
        }
    finally:
        bridge.close()
