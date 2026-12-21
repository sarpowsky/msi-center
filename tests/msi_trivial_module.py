"""Test-only module and authorizer used by M2 daemon tests (never shipped)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from msi_center.core.modules import ApplyOptions, ApplyResult, DeviceContext, ModuleStatus
from msi_center.core.schema import SettingSpec, SettingsSchema

TRIVIAL_SCHEMA = SettingsSchema(
    [
        SettingSpec(key="value", kind="int", label="Value", min_value=0, max_value=100),
        SettingSpec(key="enabled", kind="bool", label="Enabled"),
        SettingSpec(
            key="ec_curve",
            kind="list",
            label="EC curve",
            risk="experimental",
            persist="session_only",
        ),
    ]
)


class TrivialModule:
    name = "trivial"
    title = "Trivial Test Module"
    description = "Test-only module for daemon/protocol tests"
    requires: tuple[str, ...] = ()
    provides_ui = False

    def __init__(self, available: bool = True) -> None:
        self._available = available
        self._state: dict[str, Any] = {"value": 5, "enabled": False, "ec_curve": []}
        self.probe_count = 0

    def probe(self, ctx: DeviceContext) -> ModuleStatus:
        self.probe_count += 1
        if not self._available:
            return ModuleStatus(state="unavailable", reason="hardware_missing")
        return ModuleStatus(state="available", capabilities={"trivial.works": {"unit": None}})

    def schema(self) -> SettingsSchema:
        return TRIVIAL_SCHEMA

    def get_state(self) -> dict[str, Any]:
        return dict(self._state)

    def apply(self, patch: Mapping[str, Any], options: ApplyOptions) -> ApplyResult:
        for key, value in patch.items():
            self._state[key] = value
        applied = dict(patch)
        return ApplyResult(
            module=self.name,
            requested=dict(patch),
            applied=applied,
            read_back=dict(self._state),
            verification="read_back",
        )

    def export_profile(self) -> dict[str, Any]:
        return dict(self._state)

    def on_profile(
        self, settings: Mapping[str, Any], options: ApplyOptions
    ) -> ApplyResult:
        return self.apply(settings, options)

    def on_boot_restore(self, saved: Mapping[str, Any]) -> ApplyResult:
        return self.apply(saved, ApplyOptions())


class RecordingAuthorizer:
    def __init__(
        self,
        allowed: bool = True,
        denied_actions: set[str] | None = None,
    ) -> None:
        self.allowed = allowed
        self.denied_actions = denied_actions or set()
        self.calls: list[tuple[str, str]] = []

    async def check(self, action: str, sender: str) -> bool:
        self.calls.append((action, sender))
        if not self.allowed:
            return False
        return action not in self.denied_actions
