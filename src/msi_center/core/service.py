"""Single-writer daemon service API (transport-independent)."""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import threading
import time
from collections.abc import Callable, Mapping
from typing import Any, Protocol, runtime_checkable

from msi_center import __version__
from msi_center.backends.host import HostSystem
from msi_center.core.config import DaemonConfig, load_config
from msi_center.core.doctor import build_doctor_report, doctor_dict
from msi_center.core.errors import (
    MsiCenterError,
    NotAuthorizedError,
    UnavailableError,
    ValidationError,
)
from msi_center.core.modules import (
    ApplyOptions,
    ApplyResult,
    DeviceContext,
    Module,
    ModuleRegistry,
    ModuleStatus,
)
from msi_center.core.snapshot import (
    DeviceSnapshot,
    collect_snapshot,
    collect_telemetry,
    snapshot_changed,
    status_dict,
)
from msi_center.core.stores import (
    BUILTIN_PROFILES,
    AutomationStore,
    ProfileStore,
    StateStore,
    _parse_profile_toml,
    dump_profile_toml,
    validate_automation_rules,
    validate_profile_data,
    validate_profile_name,
)

API_VERSION = "1"
APPLY_ORDER = ("performance", "battery", "system_controls", "lighting", "fan_thermal")
MAX_PROFILE_BYTES = 64 * 1024
MAX_RESTORE_RETRIES = 5
SignalSink = Callable[[str, tuple[Any, ...]], None]


@runtime_checkable
class Authorizer(Protocol):
    async def check(self, action: str, sender: str) -> bool: ...


class DaemonService:
    def __init__(
        self,
        host: HostSystem,
        registry: ModuleRegistry,
        authorizer: Authorizer,
        config: DaemonConfig | None = None,
        signal_sink: SignalSink | None = None,
        telemetry_min_interval: float = 1.0,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._host = host
        self._registry = registry
        self._authorizer = authorizer
        self._config = config if config is not None else load_config(host)
        self._lock = threading.RLock()
        self._state_store = StateStore(host)
        self._profile_store = ProfileStore(host)
        self._automation_store = AutomationStore(host)
        self._signal_sink = signal_sink
        self._clock = clock if clock is not None else time.monotonic
        self._telemetry_min_interval = float(telemetry_min_interval)
        self._last_telemetry_emit_time = self._clock()
        self._snapshot_generation = 0
        self._snapshot: DeviceSnapshot = collect_snapshot(host)
        self._statuses: dict[str, ModuleStatus] = self._registry.probe_all(
            DeviceContext(self._snapshot, self._host, config=self._config)
        )
        self._last_telemetry_emitted_state: dict[str, Any] | None = None
        if "system" in self._registry.names():
            self._last_telemetry_emitted_state = copy.deepcopy(
                self._registry.get("system").get_state()
            )
        self._ppd_profile: str | None = None
        self._last_trigger_key: str | None = None
        self._manual_override_key: str | None = None
        self._last_auto_succeeded = False
        self._restore_status: dict[str, Any] = {
            "state": "idle",
            "profile": None,
            "pending": [],
            "warnings": [],
            "errors": [],
            "attempts": 0,
            "retries": 0,
        }
        self._restore_pending = False
        # Device changes first seen by an apply's own refresh, not yet post-processed.
        self._unprocessed_change = False
        self._ops_lock: asyncio.Lock | None = None
        self._ops_lock_loop: asyncio.AbstractEventLoop | None = None
        self._logger = logging.getLogger("msi_center.daemon")

    @property
    def config(self) -> DaemonConfig:
        return self._config

    def set_signal_sink(self, sink: SignalSink | None) -> None:
        self._signal_sink = sink

    def _emit(self, name: str, *args: Any) -> None:
        if self._signal_sink is not None:
            self._signal_sink(name, tuple(args))

    async def _authorize(self, action: str, sender: str) -> None:
        if not await self._authorizer.check(action, sender):
            raise NotAuthorizedError(f"polkit action denied: {action}")

    def _operation_lock(self) -> asyncio.Lock:
        """Return a per-event-loop lock serializing restore/automation/profile work."""
        loop = asyncio.get_running_loop()
        with self._lock:
            if self._ops_lock is None or self._ops_lock_loop is not loop:
                self._ops_lock = asyncio.Lock()
                self._ops_lock_loop = loop
            return self._ops_lock

    def _clear_pending_restore_module_locked(self, module_name: str) -> None:
        pending = self._restore_status.get("pending")
        if isinstance(pending, list) and module_name in pending:
            remaining = [item for item in pending if item != module_name]
            self._restore_status["pending"] = remaining
            self._restore_pending = bool(remaining)
            if not remaining and self._restore_status.get("state") == "degraded":
                self._restore_status["state"] = "applied"

    # ------------------------------------------------------------------
    # Read-only API
    # ------------------------------------------------------------------
    def get_info(self) -> dict[str, Any]:
        with self._lock:
            snapshot = self._snapshot
            profile = snapshot.board_profile.id if snapshot.board_profile is not None else ""
            return {
                "api_version": API_VERSION,
                "daemon_version": __version__,
                "product_name": snapshot.identity.product_name or "",
                "board_name": snapshot.identity.board_name or "",
                "profile": profile,
                "kernel_release": snapshot.kernel_release,
            }

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            payload = status_dict(self._snapshot)
        payload["api_version"] = API_VERSION
        return payload

    def list_modules(self) -> list[dict[str, Any]]:
        with self._lock:
            return [
                self._registry.info(name, self._statuses[name]).to_dict()
                for name in self._registry.names()
            ]

    def get_schema(self, module_name: str) -> dict[str, Any]:
        with self._lock:
            return self._registry.get(module_name).schema().to_dict()

    def get_state(self, module_name: str) -> dict[str, Any]:
        with self._lock:
            return self._registry.get(module_name).get_state()

    def get_all_states(self) -> dict[str, Any]:
        with self._lock:
            return {name: self.get_state(name) for name in self._registry.names()}

    def doctor(self, include_dump: bool = False) -> dict[str, Any]:
        with self._lock:
            report = build_doctor_report(self._snapshot)
            return doctor_dict(report, self._snapshot, include_dump=include_dump)

    def collect_snapshot_data(self) -> DeviceSnapshot:
        """Collect a full snapshot without touching shared service state (thread-safe)."""
        return collect_snapshot(self._host)

    def collect_telemetry_data(self) -> tuple[DeviceSnapshot, int]:
        """Collect lightweight telemetry relative to the current snapshot generation."""
        with self._lock:
            base = self._snapshot
            generation = self._snapshot_generation
        return collect_telemetry(self._host, base), generation

    def apply_snapshot(self, snapshot: DeviceSnapshot) -> dict[str, Any]:
        with self._lock:
            changed = snapshot_changed(self._snapshot, snapshot)
            self._snapshot = snapshot
            self._snapshot_generation += 1
            self._statuses = self._registry.probe_all(
                DeviceContext(snapshot, self._host, config=self._config)
            )
            if changed:
                self._emit("DeviceChanged")
            return {
                "changed": changed,
                "modules": {name: status.to_dict() for name, status in self._statuses.items()},
            }

    def _sync_telemetry_state_locked(self, snapshot: DeviceSnapshot) -> bool:
        changed = snapshot_changed(self._snapshot, snapshot)
        self._snapshot = snapshot
        self._snapshot_generation += 1
        if changed:
            self._statuses = self._registry.probe_all(
                DeviceContext(snapshot, self._host, config=self._config)
            )
            self._emit("DeviceChanged")
        else:
            for module in self._registry.modules():
                updater = getattr(module, "update_snapshot", None)
                if callable(updater):
                    updater(snapshot)
            if "system" in self._registry.names():
                self._statuses["system"] = self._registry.get("system").probe(
                    DeviceContext(snapshot, self._host, config=self._config)
                )
        return changed

    def _maybe_emit_system_state_locked(self) -> bool:
        if "system" not in self._registry.names():
            return False
        state = self._registry.get("system").get_state()
        now = self._clock()
        if (
            state != self._last_telemetry_emitted_state
            and now - self._last_telemetry_emit_time >= self._telemetry_min_interval
        ):
            self._last_telemetry_emitted_state = copy.deepcopy(state)
            self._last_telemetry_emit_time = now
            self._emit(
                "ModuleStateChanged",
                "system",
                json.dumps(state, ensure_ascii=False, sort_keys=True),
            )
            return True
        return False

    def apply_telemetry(
        self,
        snapshot: DeviceSnapshot,
        generation: int | None = None,
    ) -> dict[str, Any]:
        """Apply a polled snapshot, cache telemetry and emit throttled signals."""
        with self._lock:
            if generation is not None and generation < self._snapshot_generation:
                return {"changed": False, "stale": True, "telemetry_signaled": False}
            changed = self._sync_telemetry_state_locked(snapshot)
            changed = changed or self._unprocessed_change
            self._unprocessed_change = False
            signaled = self._maybe_emit_system_state_locked()
            return {"changed": changed, "stale": False, "telemetry_signaled": signaled}

    def rescan(self, snapshot: DeviceSnapshot | None = None) -> dict[str, Any]:
        new_snapshot = snapshot if snapshot is not None else self.collect_snapshot_data()
        return self.apply_snapshot(new_snapshot)

    def on_resume(self) -> dict[str, Any]:
        return self.rescan()

    async def shutdown(self) -> dict[str, Any]:
        """Give modules a best-effort shutdown hook (e.g. revert experimental fans)."""
        async with self._operation_lock():
            return await asyncio.to_thread(self._shutdown_modules)

    def _shutdown_modules(self) -> dict[str, Any]:
        results: dict[str, Any] = {}
        errors: list[str] = []
        with self._lock:
            modules = list(self._registry.modules())
        for module in modules:
            hook = getattr(module, "on_shutdown", None)
            if not callable(hook):
                continue
            try:
                result = hook()
            except Exception as exc:
                errors.append(f"{module.name}: {exc}")
                self._logger.warning("module %s shutdown hook failed: %s", module.name, exc)
                continue
            if result is not None:
                results[module.name] = (
                    result.to_dict() if hasattr(result, "to_dict") else result
                )
        return {"results": results, "errors": errors}

    def handle_prepare_for_sleep(self, starting: bool) -> dict[str, Any] | None:
        if starting:
            return None
        return self.on_resume()

    # ------------------------------------------------------------------
    # Writes
    # ------------------------------------------------------------------
    def _check_module_usable(self, module_name: str) -> Module:
        module = self._registry.get(module_name)
        status = self._statuses.get(module_name, ModuleStatus())
        if status.state == "unavailable":
            raise UnavailableError(
                f"module {module_name} is unavailable: {status.reason or 'unknown reason'}"
            )
        return module

    def _module_requires_experimental(
        self, module: Module, patch: Mapping[str, Any]
    ) -> bool:
        checker = getattr(module, "requires_experimental", None)
        if callable(checker):
            return bool(checker(patch))
        return module.schema().has_experimental(list(patch.keys()))

    def _check_experimental(self, module: Module, patch: Mapping[str, Any]) -> bool:
        return self._module_requires_experimental(module, patch)

    async def apply(
        self,
        module_name: str,
        patch: Mapping[str, Any],
        options: Mapping[str, Any] | None,
        sender: str,
    ) -> dict[str, Any]:
        async with self._operation_lock():
            with self._lock:
                module = self._check_module_usable(module_name)
                if not isinstance(patch, Mapping) or not patch:
                    raise ValidationError("empty settings patch")
                schema = module.schema()
                normalized = schema.validate(patch)
                requires_experimental = self._module_requires_experimental(
                    module, normalized
                )
            apply_options = ApplyOptions.from_dict(options)
            if requires_experimental:
                await self._authorize("org.msicenter.experimental", sender)
            else:
                await self._authorize("org.msicenter.apply", sender)
            # Re-check after awaiting authorization and run blocking hardware I/O off
            # the event loop; the lock keeps rescan/probe/apply serialized.
            def run_apply() -> dict[str, Any]:
                with self._lock:
                    current = self._check_module_usable(module_name)
                    result = current.apply(normalized, apply_options)
                    recorded = self._record_apply(current, result)
                    if result.applied:
                        self._clear_pending_restore_module_locked(module_name)
                    return recorded

            return await asyncio.to_thread(run_apply)

    def _record_apply(self, module: Module, result: ApplyResult) -> dict[str, Any]:
        if result.applied:
            schema = module.schema()
            persisted: dict[str, Any] = {}
            for key, value in result.applied.items():
                spec = schema.spec(key)
                if spec is not None and spec.persist == "daemon":
                    persisted[key] = value
            if persisted:
                stored = self._stored_modules()
                current = dict(stored.get(module.name, {}))
                current.update(persisted)
                stored[module.name] = current
                self._state_store.set("modules", stored)
            if self._sync_telemetry_state_locked(
                collect_telemetry(self._host, self._snapshot)
            ):
                # Let the next poll run automation/restore for this change.
                self._unprocessed_change = True
            self._maybe_emit_system_state_locked()
            state = module.get_state()
            self._emit(
                "ModuleStateChanged",
                module.name,
                json.dumps(state, ensure_ascii=False, sort_keys=True),
            )
        return result.to_dict()

    def _stored_modules(self) -> dict[str, dict[str, Any]]:
        raw = self._state_store.get("modules", {})
        if not isinstance(raw, dict):
            return {}
        return {
            str(name): dict(settings)
            for name, settings in raw.items()
            if isinstance(settings, dict)
        }

    # ------------------------------------------------------------------
    # Profiles
    # ------------------------------------------------------------------
    def list_profiles(self) -> list[dict[str, Any]]:
        with self._lock:
            active = self._state_store.get("active_profile")
        profiles = self._profile_store.list_profiles()
        return [
            {**profile, "active": profile["name"] == active}
            for profile in profiles
        ]

    def get_profile(self, name: str) -> dict[str, Any]:
        profile = self._profile_store.get_profile(name)
        with self._lock:
            active = self._state_store.get("active_profile")
        return {**profile, "active": profile["name"] == active}

    def export_profile(self, name: str) -> dict[str, Any]:
        profile = self._profile_store.get_profile(name)
        return {
            "name": profile["name"],
            "schema_version": profile["schema_version"],
            "toml": dump_profile_toml(profile),
        }

    def _validate_module_settings(
        self, module: Module, settings: Mapping[str, Any]
    ) -> dict[str, Any]:
        validated = module.schema().validate(settings)
        validator = getattr(module, "validate_settings", None)
        if callable(validator):
            validator(validated)
        return validated

    def _validate_profile_modules(
        self, normalized: dict[str, Any]
    ) -> tuple[dict[str, dict[str, Any]], bool]:
        validated_modules: dict[str, dict[str, Any]] = {}
        experimental = False
        for module_name, settings in normalized["modules"].items():
            module = self._registry.get(module_name)
            validated = self._validate_module_settings(module, settings)
            if self._module_requires_experimental(module, validated):
                experimental = True
            validated_modules[module_name] = validated
        return validated_modules, experimental

    async def _store_validated_profile(
        self,
        name: str,
        normalized: dict[str, Any],
        sender: str,
    ) -> dict[str, Any]:
        validate_profile_name(name)
        if name in BUILTIN_PROFILES:
            raise ValidationError(f"cannot overwrite built-in profile: {name}")
        validated_modules, experimental = self._validate_profile_modules(normalized)
        await self._authorize("org.msicenter.profiles", sender)
        if experimental:
            await self._authorize("org.msicenter.experimental", sender)
        return self._profile_store.save_profile(name, {"modules": validated_modules})

    async def save_profile(
        self,
        name: str,
        data: Any,
        sender: str,
    ) -> dict[str, Any]:
        validate_profile_name(name)
        if name in BUILTIN_PROFILES:
            raise ValidationError(f"cannot overwrite built-in profile: {name}")
        normalized = validate_profile_data(data)
        return await self._store_validated_profile(name, normalized, sender)

    async def import_profile(
        self,
        name: str,
        toml_text: str,
        sender: str,
    ) -> dict[str, Any]:
        validate_profile_name(name)
        if name in BUILTIN_PROFILES:
            raise ValidationError(f"cannot overwrite built-in profile: {name}")
        if not isinstance(toml_text, str):
            raise ValidationError("profile TOML must be text")
        if len(toml_text.encode("utf-8", errors="replace")) > MAX_PROFILE_BYTES:
            raise ValidationError(
                f"profile TOML exceeds {MAX_PROFILE_BYTES} bytes"
            )
        normalized = _parse_profile_toml(toml_text)
        return await self._store_validated_profile(name, normalized, sender)

    def _profile_references_locked(self, name: str) -> list[str]:
        references: list[str] = []
        try:
            rules = self._automation_store.load()
        except MsiCenterError:
            rules = {}
        for key, value in rules.items():
            if key == "on_ppd_profile" and isinstance(value, Mapping):
                if name in value.values():
                    references.append("automation rules")
                    break
            elif value == name:
                references.append("automation rules")
                break
        boot = self.get_boot_restore()
        if boot.get("profile") == name:
            references.append("boot restore config")
        return references

    async def delete_profile(self, name: str, sender: str) -> dict[str, Any]:
        async with self._operation_lock():
            validate_profile_name(name)
            if name in BUILTIN_PROFILES:
                raise ValidationError(f"cannot delete built-in profile: {name}")
            self._profile_store.get_profile(name)  # existence check before auth
            with self._lock:
                references = self._profile_references_locked(name)
            if references:
                raise ValidationError(
                    f"profile {name} is in use by {' and '.join(references)}"
                )
            await self._authorize("org.msicenter.profiles", sender)
            self._profile_store.delete_profile(name)
            with self._lock:
                if self._state_store.get("active_profile") == name:
                    self._state_store.delete("active_profile")
            return {"deleted": name}

    def _ordered_names(self, names: list[str]) -> list[str]:
        present = set(names)
        ordered = [name for name in APPLY_ORDER if name in present]
        ordered.extend(sorted(present - set(ordered)))
        return ordered

    def _build_profile_plan(
        self, profile: Mapping[str, Any]
    ) -> tuple[list[tuple[Module, dict[str, Any]]], list[str]]:
        raw_modules = profile.get("modules", {})
        if not isinstance(raw_modules, Mapping):
            raise ValidationError("profile 'modules' must be an object")
        plan: list[tuple[Module, dict[str, Any]]] = []
        warnings: list[str] = []
        for module_name in self._ordered_names(list(raw_modules.keys())):
            try:
                module = self._registry.get(module_name)
            except UnavailableError:
                warnings.append(f"unknown module skipped: {module_name}")
                continue
            with self._lock:
                status = self._statuses.get(module_name, ModuleStatus())
            if status.state == "unavailable":
                warnings.append(
                    f"module {module_name} unavailable ({status.reason or 'unknown reason'}); "
                    "skipped"
                )
                continue
            settings = raw_modules[module_name]
            if not isinstance(settings, Mapping):
                warnings.append(
                    f"module {module_name} settings invalid (must be an object); skipped"
                )
                continue
            try:
                normalized = self._validate_module_settings(module, settings)
            except ValidationError as exc:
                warnings.append(
                    f"module {module_name} settings invalid ({exc}); skipped"
                )
                continue
            if normalized:
                plan.append((module, normalized))
        return plan, warnings

    async def apply_profile(
        self,
        name: str,
        options: Mapping[str, Any] | None,
        sender: str,
    ) -> dict[str, Any]:
        async with self._operation_lock():
            profile = self._profile_store.get_profile(name)
            plan, warnings = self._build_profile_plan(profile)
            apply_options = ApplyOptions.from_dict(options)
            await self._authorize("org.msicenter.apply", sender)
            if any(self._check_experimental(module, settings) for module, settings in plan):
                await self._authorize("org.msicenter.experimental", sender)
            result = await asyncio.to_thread(
                self._execute_profile_plan,
                name,
                plan,
                apply_options,
                warnings,
                bool(profile.get("modules")),
            )
            if not result["errors"]:
                with self._lock:
                    self._last_auto_succeeded = False
                    for module_name, module_result in result["results"].items():
                        if not module_result["errors"]:
                            self._clear_pending_restore_module_locked(module_name)
                    if self._config.manual_override:
                        try:
                            rules = self._automation_store.load()
                        except MsiCenterError:
                            rules = {}
                        trigger_key, _rule, _profile = self._current_trigger_locked(
                            rules
                        )
                        if trigger_key is not None:
                            self._manual_override_key = trigger_key
            return result

    def _execute_profile_plan(
        self,
        name: str,
        plan: list[tuple[Module, dict[str, Any]]],
        apply_options: ApplyOptions,
        warnings: list[str],
        had_sections: bool = True,
    ) -> dict[str, Any]:
        results: dict[str, dict[str, Any]] = {}
        errors: list[str] = []
        with self._lock:
            for module, settings in plan:
                status = self._statuses.get(module.name, ModuleStatus())
                if status.state == "unavailable":
                    warnings.append(
                        f"module {module.name} became unavailable during apply; skipped"
                    )
                    continue
                try:
                    result = module.on_profile(settings, apply_options)
                except Exception as exc:
                    errors.append(f"{module.name}: {exc}")
                    continue
                results[module.name] = self._record_apply(module, result)
                warnings.extend(result.warnings)
                errors.extend(f"{module.name}: {error}" for error in result.errors)
            if not plan and not had_sections:
                warnings.append(f"profile {name} has no applicable settings")
            total_failure = not results or any(
                result["errors"] for result in results.values()
            )
            if not total_failure:
                self._state_store.set("active_profile", name)
                self._emit("ActiveProfileChanged", name)
        return {
            "profile": name,
            "results": results,
            "warnings": warnings,
            "errors": errors,
        }

    # ------------------------------------------------------------------
    # Automation and boot restore settings
    # ------------------------------------------------------------------
    def get_auto_switch(self) -> dict[str, Any]:
        return self._automation_store.load()

    async def set_auto_switch(
        self,
        config: Mapping[str, Any],
        sender: str,
    ) -> dict[str, Any]:
        async with self._operation_lock():
            normalized = validate_automation_rules(config)
            profile_names: set[str] = set()
            for key, value in normalized.items():
                if key == "on_ppd_profile":
                    profile_names.update(str(item) for item in value.values())
                else:
                    profile_names.add(str(value))
            experimental = False
            for profile_name in sorted(profile_names):
                profile = self._profile_store.get_profile(profile_name)
                _, profile_experimental = self._validate_profile_modules(profile)
                experimental = experimental or profile_experimental
            await self._authorize("org.msicenter.apply", sender)
            if experimental:
                await self._authorize("org.msicenter.experimental", sender)
            self._automation_store.save(normalized)
            with self._lock:
                self._last_trigger_key = None
                self._manual_override_key = None
                self._last_auto_succeeded = False
            return normalized

    def set_ppd_profile(self, profile: str | None) -> None:
        with self._lock:
            self._ppd_profile = profile

    def _current_trigger_locked(
        self, rules: Mapping[str, Any]
    ) -> tuple[str | None, str | None, str | None]:
        ppd_rules = rules.get("on_ppd_profile")
        ppd_profile = self._ppd_profile
        if (
            isinstance(ppd_rules, Mapping)
            and isinstance(ppd_profile, str)
            and ppd_profile in ppd_rules
        ):
            return (
                f"on_ppd_profile:{ppd_profile}",
                "on_ppd_profile",
                str(ppd_rules[ppd_profile]),
            )
        ac_online = self._snapshot.ac_online
        if ac_online is True and isinstance(rules.get("on_ac"), str):
            return "on_ac", "on_ac", str(rules["on_ac"])
        if ac_online is False and isinstance(rules.get("on_battery"), str):
            return "on_battery", "on_battery", str(rules["on_battery"])
        return None, None, None

    async def evaluate_automation(self) -> dict[str, Any]:
        async with self._operation_lock():
            return await self._evaluate_automation_unlocked()

    async def _evaluate_automation_unlocked(self) -> dict[str, Any]:
        with self._lock:
            try:
                rules = self._automation_store.load()
            except MsiCenterError as exc:
                return {
                    "triggered": False,
                    "rule": None,
                    "profile": None,
                    "result": None,
                    "reason": f"automation_error: {exc}",
                }
            trigger_key, rule_name, profile_name = self._current_trigger_locked(rules)
            if trigger_key is None or rule_name is None or profile_name is None:
                if self._last_trigger_key is not None:
                    self._last_trigger_key = None
                    self._manual_override_key = None
                self._last_auto_succeeded = False
                return {
                    "triggered": False,
                    "rule": None,
                    "profile": None,
                    "result": None,
                    "reason": "no_rule",
                }
            trigger_changed = trigger_key != self._last_trigger_key
            if trigger_changed:
                self._last_trigger_key = trigger_key
                if self._manual_override_key != trigger_key:
                    self._manual_override_key = None
                self._last_auto_succeeded = False
            if self._config.manual_override and self._manual_override_key == trigger_key:
                return {
                    "triggered": False,
                    "rule": rule_name,
                    "profile": profile_name,
                    "result": None,
                    "reason": "manual_override",
                }
            if not trigger_changed and self._last_auto_succeeded:
                return {
                    "triggered": False,
                    "rule": rule_name,
                    "profile": profile_name,
                    "result": None,
                    "reason": "already_applied",
                }
        try:
            profile = self._profile_store.get_profile(profile_name)
            had_sections = bool(profile.get("modules"))
            plan, warnings = self._build_profile_plan(profile)
        except MsiCenterError as exc:
            with self._lock:
                self._last_auto_succeeded = True
            return {
                "triggered": False,
                "rule": rule_name,
                "profile": profile_name,
                "result": None,
                "reason": f"profile_error: {exc}",
            }
        result = await asyncio.to_thread(
            self._execute_profile_plan,
            profile_name,
            plan,
            ApplyOptions(),
            warnings,
            had_sections,
        )
        if had_sections:
            succeeded = bool(result["results"]) and not result["errors"]
        else:
            succeeded = True
        with self._lock:
            self._last_auto_succeeded = succeeded
            self._emit("AutoSwitchTriggered", rule_name, profile_name)
        return {
            "triggered": True,
            "rule": rule_name,
            "profile": profile_name,
            "result": result,
            "reason": None,
        }

    def get_boot_restore(self) -> dict[str, Any]:
        with self._lock:
            stored = self._state_store.get("boot_restore")
        if isinstance(stored, dict):
            return stored
        return {"profile": self._config.fallback_boot_profile, "modules": {}}

    async def set_boot_restore(
        self,
        config: Mapping[str, Any],
        sender: str,
    ) -> dict[str, Any]:
        async with self._operation_lock():
            if not isinstance(config, Mapping):
                raise ValidationError("boot restore config must be an object")
            unknown = set(config) - {"profile", "modules"}
            if unknown:
                raise ValidationError(f"unknown boot restore field: {sorted(unknown)[0]}")
            profile = config.get("profile")
            experimental = False
            if profile is not None:
                if not isinstance(profile, str):
                    raise ValidationError("boot restore profile must be a string or null")
                validate_profile_name(profile)
                profile_data = self._profile_store.get_profile(profile)
                _, profile_experimental = self._validate_profile_modules(profile_data)
                experimental = experimental or profile_experimental
            raw_modules = config.get("modules", {})
            if not isinstance(raw_modules, Mapping):
                raise ValidationError("boot restore modules must be an object")
            normalized_modules: dict[str, dict[str, Any]] = {}
            for module_name, settings in raw_modules.items():
                module = self._registry.get(str(module_name))
                if not isinstance(settings, Mapping):
                    raise ValidationError(
                        f"settings for module {module_name} must be an object"
                    )
                validated = self._validate_module_settings(module, settings)
                if self._check_experimental(module, validated):
                    experimental = True
                normalized_modules[str(module_name)] = validated
            normalized: dict[str, Any] = {"profile": profile, "modules": normalized_modules}
            await self._authorize("org.msicenter.apply", sender)
            if experimental:
                await self._authorize("org.msicenter.experimental", sender)
            with self._lock:
                self._state_store.set("boot_restore", normalized)
            return normalized

    async def clear_boot_restore(self, sender: str) -> dict[str, Any]:
        async with self._operation_lock():
            await self._authorize("org.msicenter.apply", sender)
            with self._lock:
                self._state_store.delete("boot_restore")
            return self.get_boot_restore()

    # ------------------------------------------------------------------
    # Boot / resume restore
    # ------------------------------------------------------------------
    def get_restore_status(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._restore_status)

    def _build_restore_plan(
        self, *, prefer_persisted: bool = False
    ) -> tuple[dict[str, dict[str, Any]], list[str], str | None, list[str]]:
        """Merge persisted daemon settings, boot profile and explicit restore modules.

        Boot precedence (lowest to highest): last-applied daemon settings in state.json,
        boot profile sections, explicit ``boot_restore.modules``. Resume precedence puts
        last-applied daemon settings last so a fresh boot profile cannot undo later user
        or automation changes. ``/etc`` is only read through the admin fallback profile
        and is never written.
        """
        persisted_layer: dict[str, dict[str, Any]] = {
            module_name: dict(settings)
            for module_name, settings in self._stored_modules().items()
            if isinstance(settings, Mapping)
        }
        plan_warnings: list[str] = []
        plan_issues: list[str] = []
        config = self.get_boot_restore()
        raw_profile = config.get("profile")
        profile_name: str | None = None
        profile_layer: dict[str, dict[str, Any]] = {}
        if isinstance(raw_profile, str) and raw_profile:
            try:
                profile = self._profile_store.get_profile(raw_profile)
            except ValidationError as exc:
                warning = f"restore profile {raw_profile} unavailable: {exc}"
                plan_warnings.append(warning)
                plan_issues.append(warning)
            else:
                profile_name = raw_profile
                modules = profile.get("modules", {})
                if isinstance(modules, Mapping):
                    for module_name, settings in modules.items():
                        if isinstance(module_name, str) and isinstance(settings, Mapping):
                            profile_layer.setdefault(module_name, {}).update(dict(settings))
        explicit_layer: dict[str, dict[str, Any]] = {}
        explicit = config.get("modules", {})
        if isinstance(explicit, Mapping):
            for module_name, settings in explicit.items():
                if isinstance(module_name, str) and isinstance(settings, Mapping):
                    explicit_layer.setdefault(module_name, {}).update(dict(settings))
        if prefer_persisted:
            layers = [profile_layer, explicit_layer, persisted_layer]
        else:
            layers = [persisted_layer, profile_layer, explicit_layer]
        merged: dict[str, dict[str, Any]] = {}
        for layer in layers:
            for module_name, settings in layer.items():
                merged.setdefault(module_name, {}).update(settings)
        ordered: dict[str, dict[str, Any]] = {}
        for module_name in self._ordered_names(list(merged.keys())):
            if merged[module_name]:
                ordered[module_name] = merged[module_name]
        return ordered, plan_warnings, profile_name, plan_issues

    def _pending_restore_modules(self, plan: Mapping[str, Mapping[str, Any]]) -> list[str]:
        pending: list[str] = []
        with self._lock:
            for module_name in plan:
                if module_name not in self._registry.names():
                    continue
                status = self._statuses.get(module_name, ModuleStatus())
                if status.state == "unavailable":
                    pending.append(module_name)
        return pending

    def _apply_restore_plan(
        self,
        plan: Mapping[str, Mapping[str, Any]],
        plan_warnings: list[str],
        profile_name: str | None,
    ) -> tuple[list[str], list[str], list[str], list[str]]:
        warnings = list(plan_warnings)
        pending: list[str] = []
        errors: list[str] = []
        issues: list[str] = []
        applied_any = False
        with self._lock:
            for module_name, settings in plan.items():
                if module_name not in self._registry.names():
                    message = f"unknown module skipped during restore: {module_name}"
                    warnings.append(message)
                    issues.append(message)
                    continue
                module = self._registry.get(module_name)
                status = self._statuses.get(module_name, ModuleStatus())
                if status.state == "unavailable":
                    pending.append(module_name)
                    warnings.append(
                        f"module {module_name} unavailable "
                        f"({status.reason or 'unknown reason'}); restore pending"
                    )
                    continue
                try:
                    normalized = self._validate_module_settings(module, settings)
                except ValidationError as exc:
                    errors.append(f"{module_name}: {exc}")
                    continue
                if not normalized:
                    continue
                try:
                    result = module.on_boot_restore(normalized)
                except Exception as exc:
                    errors.append(f"{module_name}: {exc}")
                    continue
                self._record_apply(module, result)
                if result.applied:
                    applied_any = True
                warnings.extend(result.warnings)
                errors.extend(f"{module_name}: {error}" for error in result.errors)
            if applied_any:
                self._last_trigger_key = None
                self._last_auto_succeeded = False
            if profile_name is not None and not errors and applied_any:
                self._state_store.set("active_profile", profile_name)
                self._emit("ActiveProfileChanged", profile_name)
        return pending, errors, issues, warnings

    async def _wait_for_restore_ready(
        self,
        plan: Mapping[str, Mapping[str, Any]],
        wait_timeout: float,
        retry_interval: float,
    ) -> int:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + max(0.0, float(wait_timeout))
        interval = max(0.001, float(retry_interval))
        attempts = 0
        while True:
            attempts += 1
            pending = self._pending_restore_modules(plan)
            if not pending or loop.time() >= deadline:
                return attempts
            remaining = deadline - loop.time()
            await asyncio.sleep(min(interval, max(remaining, 0.0)))
            snapshot = await asyncio.to_thread(self.collect_snapshot_data)
            await asyncio.to_thread(self.apply_snapshot, snapshot)

    def _record_restore_status(
        self,
        *,
        state: str,
        profile: str | None,
        pending: list[str],
        warnings: list[str],
        errors: list[str],
        attempts: int,
        retries: int = 0,
    ) -> dict[str, Any]:
        with self._lock:
            status = {
                "state": state,
                "profile": profile,
                "pending": pending,
                "warnings": warnings,
                "errors": errors,
                "attempts": attempts,
                "retries": retries,
            }
            self._restore_status = status
            self._restore_pending = bool(pending)
            return copy.deepcopy(status)

    async def restore_on_boot(
        self,
        wait_timeout: float = 15.0,
        retry_interval: float = 0.5,
        evaluate: bool = False,
    ) -> dict[str, Any]:
        async with self._operation_lock():
            return await self._restore_on_boot_unlocked(
                wait_timeout, retry_interval, evaluate
            )

    async def _restore_on_boot_unlocked(
        self,
        wait_timeout: float,
        retry_interval: float,
        evaluate: bool,
    ) -> dict[str, Any]:
        plan, plan_warnings, profile_name, plan_issues = self._build_restore_plan()
        if not plan and not plan_issues:
            status = self._record_restore_status(
                state="idle",
                profile=None,
                pending=[],
                warnings=[],
                errors=[],
                attempts=0,
                retries=0,
            )
            if evaluate:
                await self._evaluate_automation_unlocked()
            return status
        attempts = await self._wait_for_restore_ready(
            plan, wait_timeout, retry_interval
        )
        pending, errors, issues, warnings = await asyncio.to_thread(
            self._apply_restore_plan, plan, plan_warnings, profile_name
        )
        degraded = bool(pending or errors or issues or plan_issues)
        status = self._record_restore_status(
            state="degraded" if degraded else "applied",
            profile=profile_name,
            pending=pending,
            warnings=warnings,
            errors=errors,
            attempts=attempts,
            retries=0,
        )
        if evaluate:
            await self._evaluate_automation_unlocked()
        return status

    async def restore_after_resume(
        self,
        wait_timeout: float = 15.0,
        retry_interval: float = 0.5,
        evaluate: bool = False,
    ) -> dict[str, Any]:
        async with self._operation_lock():
            return await self._restore_after_resume_unlocked(
                wait_timeout, retry_interval, evaluate
            )

    async def _restore_after_resume_unlocked(
        self,
        wait_timeout: float,
        retry_interval: float,
        evaluate: bool,
    ) -> dict[str, Any]:
        # Always re-probe after resume: hidraw numbers and power_supply nodes may change.
        snapshot = await asyncio.to_thread(self.collect_snapshot_data)
        await asyncio.to_thread(self.apply_snapshot, snapshot)
        plan, plan_warnings, profile_name, plan_issues = self._build_restore_plan(
            prefer_persisted=True
        )
        if not plan and not plan_issues:
            status = self._record_restore_status(
                state="idle",
                profile=None,
                pending=[],
                warnings=[],
                errors=[],
                attempts=0,
                retries=0,
            )
            if evaluate:
                await self._evaluate_automation_unlocked()
            return status
        attempts = await self._wait_for_restore_ready(
            plan, wait_timeout, retry_interval
        )
        pending, errors, issues, warnings = await asyncio.to_thread(
            self._apply_restore_plan, plan, plan_warnings, profile_name
        )
        degraded = bool(pending or errors or issues or plan_issues)
        status = self._record_restore_status(
            state="degraded" if degraded else "applied",
            profile=profile_name,
            pending=pending,
            warnings=warnings,
            errors=errors,
            attempts=attempts,
            retries=0,
        )
        if evaluate:
            await self._evaluate_automation_unlocked()
        return status

    async def _retry_pending_restore_unlocked(self) -> None:
        with self._lock:
            pending_before = list(self._restore_status.get("pending", []))
            previous_attempts = int(self._restore_status.get("attempts", 0))
            retries = int(self._restore_status.get("retries", 0))
            previous_profile = self._restore_status.get("profile")
        if not pending_before or retries >= MAX_RESTORE_RETRIES:
            return
        plan, plan_warnings, profile_name, plan_issues = self._build_restore_plan()
        sub_plan = {
            module_name: plan[module_name]
            for module_name in pending_before
            if module_name in plan
        }
        pending, errors, issues, warnings = await asyncio.to_thread(
            self._apply_restore_plan, sub_plan, plan_warnings, profile_name
        )
        degraded = bool(pending or errors or issues or plan_issues)
        self._record_restore_status(
            state="degraded" if degraded else "applied",
            profile=profile_name if profile_name is not None else previous_profile,
            pending=pending,
            warnings=warnings,
            errors=errors,
            attempts=previous_attempts + 1,
            retries=retries + 1,
        )

    async def process_post_snapshot(self) -> None:
        async with self._operation_lock():
            if self._restore_pending:
                await self._retry_pending_restore_unlocked()
            await self._evaluate_automation_unlocked()
