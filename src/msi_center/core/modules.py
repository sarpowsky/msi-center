"""Module contract, registry and typed apply results."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from msi_center.backends.host import HostSystem
from msi_center.core.errors import UnavailableError, ValidationError
from msi_center.core.schema import SettingsSchema
from msi_center.core.snapshot import DeviceSnapshot

if TYPE_CHECKING:
    from msi_center.core.config import DaemonConfig


@dataclass(frozen=True)
class ApplyOptions:
    save: bool = False

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> ApplyOptions:
        if data is None:
            return cls()
        if not isinstance(data, Mapping):
            raise ValidationError("options must be an object")
        unknown = set(data) - {"save"}
        if unknown:
            raise ValidationError(f"unknown option: {sorted(unknown)[0]}")
        save = data.get("save", False)
        if not isinstance(save, bool):
            raise ValidationError("option 'save' must be a boolean")
        return cls(save=save)


@dataclass(frozen=True)
class DeviceContext:
    snapshot: DeviceSnapshot
    host: HostSystem | None = None
    config: DaemonConfig | None = None


@dataclass(frozen=True)
class ModuleStatus:
    state: str = "unavailable"
    reason: str | None = None
    capabilities: dict[str, dict[str, Any]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.state not in {"available", "degraded", "unavailable"}:
            raise ValueError(f"invalid module state: {self.state!r}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "reason": self.reason,
            "capabilities": dict(self.capabilities),
        }


@dataclass(frozen=True)
class ApplyResult:
    module: str
    requested: dict[str, Any]
    applied: dict[str, Any]
    read_back: dict[str, Any] | None = None
    verification: str = "write_ack"
    warnings: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.verification not in {"read_back", "write_ack", "none"}:
            raise ValueError(f"invalid verification mode: {self.verification!r}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "module": self.module,
            "requested": dict(self.requested),
            "applied": dict(self.applied),
            "read_back": None if self.read_back is None else dict(self.read_back),
            "verification": self.verification,
            "warnings": list(self.warnings),
            "errors": list(self.errors),
        }


@dataclass(frozen=True)
class ModuleInfo:
    name: str
    title: str
    description: str
    requires: tuple[str, ...]
    provides_ui: bool
    status: ModuleStatus

    @classmethod
    def from_module(cls, module: Module, status: ModuleStatus) -> ModuleInfo:
        return cls(
            name=module.name,
            title=module.title,
            description=module.description,
            requires=tuple(module.requires),
            provides_ui=bool(module.provides_ui),
            status=status,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.name,
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "requires": list(self.requires),
            "provides_ui": self.provides_ui,
            "status": self.status.state,
            "reason": self.status.reason,
            "capabilities": self.status.capabilities,
        }


@runtime_checkable
class Module(Protocol):
    name: str
    title: str
    description: str
    requires: tuple[str, ...]
    provides_ui: bool

    def probe(self, ctx: DeviceContext) -> ModuleStatus: ...

    def schema(self) -> SettingsSchema: ...

    def get_state(self) -> dict[str, Any]: ...

    def apply(self, patch: Mapping[str, Any], options: ApplyOptions) -> ApplyResult: ...

    def export_profile(self) -> dict[str, Any]: ...

    def on_profile(
        self, settings: Mapping[str, Any], options: ApplyOptions
    ) -> ApplyResult: ...

    def on_boot_restore(self, saved: Mapping[str, Any]) -> ApplyResult: ...


class ModuleRegistry:
    def __init__(self, modules: Iterable[Module] = ()) -> None:
        self._modules: dict[str, Module] = {}
        for module in modules:
            self.register(module)

    def register(self, module: Module) -> None:
        name = module.name.strip()
        if not name:
            raise ValueError("module name must not be empty")
        if name in self._modules:
            raise ValueError(f"duplicate module: {name}")
        self._modules[name] = module

    def names(self) -> tuple[str, ...]:
        return tuple(self._modules)

    def modules(self) -> tuple[Module, ...]:
        return tuple(self._modules.values())

    def get(self, name: str) -> Module:
        try:
            return self._modules[name]
        except KeyError as exc:
            raise UnavailableError(f"unknown module: {name}") from exc

    def probe_all(self, ctx: DeviceContext) -> dict[str, ModuleStatus]:
        statuses: dict[str, ModuleStatus] = {}
        for name, module in self._modules.items():
            try:
                statuses[name] = module.probe(ctx)
            except Exception as exc:  # keep other modules usable
                statuses[name] = ModuleStatus(
                    state="unavailable",
                    reason=f"probe_failed: {exc}",
                )
        return statuses

    def info(self, name: str, status: ModuleStatus) -> ModuleInfo:
        return ModuleInfo.from_module(self.get(name), status)
