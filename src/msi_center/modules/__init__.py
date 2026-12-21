"""Static module registry point for release builds."""

from __future__ import annotations

from msi_center.core.modules import Module
from msi_center.modules.battery import BatteryModule
from msi_center.modules.fan_thermal import FanThermalModule
from msi_center.modules.lighting import LightingModule
from msi_center.modules.performance import PerformanceModule
from msi_center.modules.system import SystemModule
from msi_center.modules.system_controls import SystemControlsModule


def builtin_modules() -> tuple[Module, ...]:
    """Return modules shipped in release builds."""
    lighting: Module = LightingModule()
    performance: Module = PerformanceModule()
    battery: Module = BatteryModule()
    system_controls: Module = SystemControlsModule()
    fan_thermal: Module = FanThermalModule()
    system: Module = SystemModule()
    return (
        lighting,
        performance,
        battery,
        system_controls,
        fan_thermal,
        system,
    )
