"""Render the GUI offscreen with fake controllers (development aid, no D-Bus).

Usage: ``QT_QPA_PLATFORM=offscreen python tests/msi_gui_preview.py OUTDIR [--dark]
[--size WxH] [--scenario NAME] [--page TITLE ...]``

The data mirrors the reference Katana 15 (MS-1585). Nothing here talks to a daemon.
"""

from __future__ import annotations

import argparse
import copy
import math
import os
import sys
from collections.abc import Callable
from concurrent.futures import Future
from pathlib import Path
from typing import Any

from msi_center.clients.gui.activity import Activity, App, Gpu
from msi_center.clients.gui.usage import Usage

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _module(
    module_id: str, title: str, status: str = "available", reason: str | None = None
) -> dict[str, Any]:
    return {
        "id": module_id,
        "title": title,
        "status": status,
        "reason": reason,
        "provides_ui": True,
    }


# Same order as the daemon registry.
MODULES: list[dict[str, Any]] = [
    _module("system", "Dashboard"),
    _module("lighting", "Lighting"),
    _module("performance", "Performance"),
    _module("battery", "Battery"),
    _module("fan_thermal", "Fan & Thermal", "unavailable", "experimental_disabled"),
    _module("system_controls", "System Controls"),
]


def _setting(key: str, kind: str, label: str, description: str, **extra: Any) -> dict[str, Any]:
    return {
        "key": key,
        "kind": kind,
        "label": label,
        "description": description,
        "risk": "normal",
        "persist": "daemon",
        **extra,
    }


SCHEMAS: dict[str, dict[str, Any]] = {
    "performance": {
        "settings": [
            _setting(
                "shift_mode",
                "enum",
                "Shift mode",
                "MSI-EC performance shift mode (runtime choices from msi-ec)",
                choices=["eco", "comfort", "turbo"],
            ),
            _setting(
                "fan_mode",
                "enum",
                "Fan mode",
                "MSI-EC fan mode (runtime choices from msi-ec)",
                choices=["auto", "silent", "advanced"],
            ),
            _setting(
                "cooler_boost", "bool", "Cooler Boost", "Force maximum fan cooling via msi-ec"
            ),
        ]
    },
    "battery": {
        "settings": [
            _setting(
                "charge_limit",
                "int",
                "Charge limit",
                "Maximum battery charge percentage (charge_control_end_threshold); "
                "start threshold is derived by msi-ec as end - 10",
                min_value=0,
                max_value=100,
                unit="%",
            ),
            _setting(
                "super_battery",
                "bool",
                "Super Battery",
                "Conserve battery via msi-ec; overrides performance shift mode while enabled",
            ),
        ]
    },
    "system_controls": {
        "settings": [
            _setting("webcam", "bool", "Webcam", "Enable the built-in webcam via msi-ec"),
            _setting(
                "webcam_block",
                "bool",
                "Block webcam",
                "Block webcam access in firmware via msi-ec",
            ),
            _setting(
                "fn_key",
                "enum",
                "Fn key side",
                "Which side acts as the Fn key via msi-ec",
                choices=["left", "right"],
            ),
            _setting(
                "win_key",
                "enum",
                "Win key side",
                "Which side acts as the Windows key via msi-ec",
                choices=["left", "right"],
            ),
            _setting(
                "keyboard_backlight",
                "int",
                "Keyboard backlight",
                "Keyboard backlight brightness (0-3) via leds",
                min_value=0,
                max_value=3,
            ),
        ]
    },
    "fan_thermal": {"settings": []},
}

FAN_SCHEMA: dict[str, Any] = {
    "settings": [
        _setting(
            "mode",
            "enum",
            "Fan curve mode",
            "auto uses firmware cooling; custom applies the board-profiled EC fan curve",
            choices=["auto", "custom"],
            risk="experimental",
            persist="session_only",
        ),
        _setting(
            "curve",
            "curve",
            "Fan curve",
            "30-100°C to 0-100% fan points (2-6, monotonic temperatures and fan values, "
            "top fan >= 60%)",
            min_items=2,
            max_items=6,
            min_value=30,
            max_value=100,
            risk="experimental",
            persist="session_only",
        ),
    ]
}


def _temp(chip: str, label: str, value: float, source: str) -> dict[str, Any]:
    return {"chip": chip, "label": label, "value_c": value, "source": source}


def _fan(chip: str, label: str, value: int, unit: str) -> dict[str, Any]:
    return {"chip": chip, "label": label, "value": value, "unit": unit, "source": chip}


BATTERY_ITEM: dict[str, Any] = {
    "name": "BAT1",
    "capacity_percent": 78,
    "status": "Not charging",
    "health_percent": 83,
    "charge_limit": 80,
    "charge_start": 70,
}

STATES: dict[str, dict[str, Any]] = {
    "system": {
        "available": True,
        "status": "available",
        "reason": None,
        "device": {
            "product_name": "Katana 15 B12VGK",
            "board_name": "MS-1585",
            "bios_version": "E1585IMS.10A",
            "kernel_release": "7.0.9-1-cachyos",
            "board_profile": "ms-1585",
            "msi_ec_fw_version": "1585EMS1.10A",
        },
        "temperatures": [
            _temp("acpitz", "temp1", 28, "hwmon1/temp1"),
            _temp("nvme", "Composite", 41, "hwmon3/temp1"),
            _temp("nvme", "Sensor 1", 41, "hwmon3/temp2"),
            _temp("nvme", "Sensor 2", 48, "hwmon3/temp3"),
            _temp("spd5118", "temp1", 44, "hwmon5/temp1"),
            _temp("spd5118", "temp1", 43, "hwmon6/temp1"),
            _temp("iwlwifi_1", "temp1", 46, "hwmon7/temp1"),
            _temp("coretemp", "Package id 0", 62, "hwmon8/temp1"),
            *[
                _temp("coretemp", f"Core {core}", value, f"hwmon8/temp{core + 2}")
                for core, value in zip(
                    (0, 4, 8, 12, 16, 20, 28, 29, 30, 31),
                    (58, 62, 57, 60, 59, 56, 55, 55, 54, 55),
                    strict=True,
                )
            ],
            _temp("msi_ec", "CPU", 61, "msi_ec/cpu"),
            _temp("msi_ec", "GPU", 47, "msi_ec/gpu"),
        ],
        "fans": [
            _fan("msi_wmi_platform", "fan1", 2712, "RPM"),
            _fan("msi_wmi_platform", "fan2", 2490, "RPM"),
            _fan("msi_wmi_platform", "fan3", 0, "RPM"),
            _fan("msi_wmi_platform", "fan4", 0, "RPM"),
            _fan("msi_ec", "CPU", 2700, "RPM"),
            _fan("msi_ec", "GPU", 2480, "RPM"),
        ],
        "battery": [BATTERY_ITEM],
        "performance": {
            "shift_mode": "comfort",
            "fan_mode": "auto",
            "cooler_boost": False,
            "super_battery": False,
        },
        "warnings": [
            {
                "code": "competing_tool_installed",
                "severity": "medium",
                "message": "Competing tool OpenRGB is installed; avoid running it alongside "
                "MSI Center",
            }
        ],
    },
    "performance": {
        "available": True,
        "settings": {"shift_mode": "comfort", "fan_mode": "auto", "cooler_boost": False},
        "verification": "read_back",
    },
    "battery": {
        "available": True,
        "settings": {"charge_limit": 80, "super_battery": False},
        "charge_start": 70,
        "charge_start_derived": True,
        "battery": [BATTERY_ITEM],
        "warnings": [
            "power-profiles-daemon detected; it may also manage battery charge thresholds"
        ],
        "verification": "read_back",
    },
    "system_controls": {
        "available": True,
        "settings": {
            "webcam": True,
            "webcam_block": False,
            "fn_key": "left",
            "win_key": "right",
            "keyboard_backlight": 2,
        },
        "warnings": [],
        "verification": "read_back",
    },
    "fan_thermal": {"available": False, "reason": "experimental_disabled", "settings": {}},
    "lighting": {"known": False, "unverified": True, "settings": None},
}

FAN_STATE: dict[str, Any] = {
    "available": True,
    "experimental": True,
    "risk_notice": "Experimental EC fan curve control writes raw EC memory. "
    "A wrong curve can overheat the laptop.",
    "settings": {"mode": "custom", "curve": [[40, 25], [55, 40], [70, 60], [85, 85], [95, 100]]},
    "verification": "read_back",
}

PROFILES: list[dict[str, Any]] = [
    {"name": "balanced", "builtin": True, "schema_version": 1, "modules": {}},
    {"name": "max", "builtin": True, "schema_version": 1, "modules": {}},
    {"name": "quiet", "builtin": True, "schema_version": 1, "modules": {}},
    {
        "name": "gaming",
        "builtin": False,
        "schema_version": 1,
        "active": True,
        "modules": {
            "performance": {"shift_mode": "turbo", "fan_mode": "auto", "cooler_boost": False},
            "lighting": {"effect": "steady", "colors": [[255, 0, 0]], "zone_mask": 15},
        },
    },
    {
        "name": "lecture",
        "builtin": False,
        "schema_version": 1,
        "modules": {
            "performance": {"shift_mode": "eco", "fan_mode": "silent"},
            "battery": {"charge_limit": 80, "super_battery": True},
        },
    },
]


def _done(value: Any) -> Future[Any]:
    future: Future[Any] = Future()
    future.set_result(value)
    return future


class FakeUsage:
    """Usage reader double, so previews and tests never show this computer."""

    def __init__(self, usage: Usage | None = None) -> None:
        self.usage = usage or Usage(
            cpu_percent=23,
            memory_used=int(8.2 * 2**30),
            memory_total=int(15.4 * 2**30),
            disk_used=312 * 10**9,
            disk_total=860 * 10**9,
        )

    def read(self) -> Usage:
        return self.usage


class FakeActivity:
    """Activity reader double with made-up apps."""

    def __init__(self, activity: Activity | None = None) -> None:
        gib = 2**30
        self.activity = activity or Activity(
            (
                App(101, 1, "game-with-a-rather-long-name", 14, 5 * gib, 71, 4 * gib, True, True),
                App(102, 2, "firefox", 5.2, 2 * gib, 3, gib // 2, True, True),
                App(103, 3, "Xorg", 1.4, gib // 8, 2, gib // 4),
                App(104, 4, "code", 0.6, gib, 0, 0, True, True),
                App(105, 5, "kworker/u64:3", 0.2),
                App(106, 6, "msi-center-gui", 0.1, gib // 10, own=True),
            ),
            Gpu(True, "NVIDIA GeForce RTX 4070 Laptop GPU", 76, 5 * gib, 8 * gib, 84.2),
        )

    def read(self) -> Activity:
        return self.activity


class FakeModule:
    """Module controller double: applies patches in memory, or fails as told."""

    def __init__(self, state: dict[str, Any], *, plain: bool = False) -> None:
        self.state = copy.deepcopy(state)
        self.plain = plain
        self.error: Exception | None = None
        self.result_errors: list[str] = []
        self.calls: list[tuple[dict[str, Any], bool]] = []
        self.refresh_calls = 0
        self.deferred: list[Future[Any]] | None = None
        self.state_callbacks: list[Callable[..., None]] = []
        self.availability_callbacks: list[Callable[..., None]] = []
        self.schema_callbacks: list[Callable[..., None]] = []

    def apply(self, patch: Any, save: bool = False) -> Future[Any]:
        self.calls.append((dict(patch), save))
        if self.deferred is not None:
            self.deferred.append(Future())
            return self.deferred[-1]
        if self.error is not None:
            future: Future[Any] = Future()
            future.set_exception(self.error)
            return future
        if not self.result_errors:
            settings = {**(self.state.get("settings") or {}), **patch}
            self.state = {**self.state, "settings": settings}
            if self.plain:
                self.state["known"] = True
        if self.plain:
            return _done(copy.deepcopy(self.state))
        return _done(
            {
                "result": {"errors": list(self.result_errors), "warnings": []},
                "state": copy.deepcopy(self.state),
            }
        )

    def refresh(self) -> Future[Any]:
        self.refresh_calls += 1
        return _done(copy.deepcopy(self.state))

    def subscribe_state(self, callback: Callable[..., None]) -> None:
        self.state_callbacks.append(callback)

    def subscribe_availability(self, callback: Callable[..., None]) -> None:
        self.availability_callbacks.append(callback)

    def subscribe_schema(self, callback: Callable[..., None]) -> None:
        self.schema_callbacks.append(callback)


class FakeProfiles:
    def __init__(self) -> None:
        self.profiles = copy.deepcopy(PROFILES)
        self.auto: dict[str, Any] = {"on_ac": "gaming", "on_battery": "lecture"}
        self.boot: dict[str, Any] = {"profile": "gaming", "modules": {}}
        self.calls: list[tuple[Any, ...]] = []

    def subscribe_refresh(self, callback: Callable[[], None]) -> None:
        self.refresh_callback = callback

    def list_profiles(self) -> Future[Any]:
        return _done(copy.deepcopy(self.profiles))

    def get_auto_switch(self) -> Future[Any]:
        return _done(dict(self.auto))

    def get_boot_restore(self) -> Future[Any]:
        return _done(copy.deepcopy(self.boot))

    def get_restore_status(self) -> Future[Any]:
        return _done({"state": "completed", "pending": [], "errors": []})

    def apply_profile(self, name: str, save: bool = False) -> Future[Any]:
        self.calls.append(("apply", name))
        for profile in self.profiles:
            profile["active"] = profile["name"] == name
        return _done({"profile": name, "results": {"performance": {}}, "errors": []})

    def save_profile(self, name: str, data: Any) -> Future[Any]:
        self.calls.append(("save", name, copy.deepcopy(dict(data))))
        self.profiles.append(
            {"name": name, "builtin": False, **copy.deepcopy(dict(data))}
        )
        return _done({"name": name})

    def delete_profile(self, name: str) -> Future[Any]:
        self.calls.append(("delete", name))
        self.profiles = [item for item in self.profiles if item["name"] != name]
        return _done({})

    def set_auto_switch(self, config: Any) -> Future[Any]:
        self.calls.append(("auto", copy.deepcopy(dict(config))))
        self.auto = dict(config)
        return _done(self.auto)

    def set_boot_restore(self, config: Any) -> Future[Any]:
        self.boot = dict(config)
        return _done(self.boot)

    def clear_boot_restore(self) -> Future[Any]:
        self.boot = {"profile": None, "modules": {}}
        return _done(self.boot)


def build_window(
    scenario: str = "default",
) -> tuple[Any, dict[str, FakeModule], FakeProfiles]:
    from msi_center.clients.gui.window import MainWindow

    modules = copy.deepcopy(MODULES)
    states = copy.deepcopy(STATES)
    schemas = copy.deepcopy(SCHEMAS)
    if scenario == "fan_curve":
        states["fan_thermal"] = copy.deepcopy(FAN_STATE)
        schemas["fan_thermal"] = copy.deepcopy(FAN_SCHEMA)
        modules[4].update(status="available", reason=None)
    if scenario == "no_ec":
        for module in modules:
            if module["id"] in {"performance", "battery", "system_controls"}:
                module.update(status="unavailable", reason="msi_ec_unsupported_firmware")
                states[module["id"]] = {"available": False, "settings": {}}
                schemas[module["id"]] = {"settings": []}
    if scenario == "lighting_known":
        states["lighting"] = {
            "known": True,
            "unverified": True,
            "settings": {
                "effect": "wave",
                "colors": [[255, 0, 0], [255, 120, 0], [0, 160, 255], [90, 0, 255]],
                "speed": 4.0,
                "direction": "left_to_right",
                "zone_mask": 15,
            },
        }
    controllers = {
        name: FakeModule(state, plain=name == "lighting") for name, state in states.items()
    }
    lighting = controllers["lighting"]
    profiles = FakeProfiles()
    window = MainWindow(
        modules,
        lighting,  # type: ignore[arg-type]
        states["lighting"],
        module_controllers={k: v for k, v in controllers.items() if k != "lighting"},
        module_states=states,
        module_schemas=schemas,
        profiles_controller=profiles,
    )
    return window, controllers, profiles


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("outdir", type=Path)
    parser.add_argument("--dark", action="store_true")
    parser.add_argument("--size", default="980x700")
    parser.add_argument("--scenario", default="default")
    parser.add_argument("--page", action="append", default=[])
    args = parser.parse_args(argv)

    from PyQt6.QtWidgets import QApplication

    from msi_center.clients.gui.dashboard_page import DashboardPage
    from msi_center.clients.gui.theme import apply_theme, force_scheme

    app = QApplication(sys.argv[:1])
    force_scheme(args.dark)
    apply_theme(app)
    window, _controllers, _profiles = build_window(args.scenario)
    dashboard = window.pages.get("system")
    if isinstance(dashboard, DashboardPage):
        dashboard.usage = FakeUsage()
        dashboard.monitor.reader = FakeActivity()
        dashboard._show_activity(FakeActivity().read())
        dashboard._sample()
        for index in range(110):
            warm = 22 * (1 - math.exp(-max(0, index - 30) / 10))
            cool = 17 * (1 - math.exp(-max(0, index - 72) / 12))
            wave = 2 * math.sin(index / 9) + index * 7 % 3
            dashboard.chart.add_sample(55 + wave + warm - cool, 44 + (warm - cool) / 2)
            if index == 30:
                dashboard.chart.add_mark("shift_mode", "Turbo")
            if index == 72:
                dashboard.chart.add_mark("shift_mode", "Comfort")
        dashboard.chart.add_sample(62, 47)
    width, height = (int(part) for part in args.size.split("x"))
    window.resize(width, height)
    window.show()
    args.outdir.mkdir(parents=True, exist_ok=True)
    if args.scenario == "offline":
        window.show_unavailable("cannot connect to msi-centered daemon: name not found")
        app.processEvents()
        window.grab().save(str(args.outdir / "offline.png"))
        return 0
    for row in range(window.module_list.count()):
        item = window.module_list.item(row)
        title = item.text()
        if args.page and title not in args.page:
            continue
        window.module_list.setCurrentRow(row)
        for _ in range(5):
            app.processEvents()
        slug = title.lower().replace(" & ", "-").replace(" ", "-")
        target = args.outdir / f"{slug}.png"
        window.grab().save(str(target))
        print(target)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
