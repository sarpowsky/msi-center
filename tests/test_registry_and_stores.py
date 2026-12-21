from __future__ import annotations

import json
from pathlib import Path

import pytest
from msi_test_helpers import write_text

from msi_center.backends.host import HostSystem
from msi_center.core.config import DaemonConfig, load_config
from msi_center.core.errors import BackendError, ConfigError, UnavailableError, ValidationError
from msi_center.core.modules import ModuleInfo, ModuleRegistry, ModuleStatus
from msi_center.core.schema import SettingSpec, SettingsSchema
from msi_center.core.stores import (
    BUILTIN_PROFILES,
    AutomationStore,
    ProfileStore,
    StateStore,
)


class _DummyModule:
    name = "dummy"
    title = "Dummy"
    description = "Dummy module"
    requires: tuple[str, ...] = ()
    provides_ui = False

    def probe(self, ctx: object) -> ModuleStatus:
        return ModuleStatus(state="available", capabilities={"dummy.works": {"unit": None}})

    def schema(self) -> SettingsSchema:
        return SettingsSchema([SettingSpec(key="value", kind="int", label="Value")])

    def get_state(self) -> dict[str, object]:
        return {"value": 1}

    def apply(self, patch: dict[str, object], opts: object) -> object:
        raise NotImplementedError

    def export_profile(self) -> dict[str, object]:
        return {}

    def on_profile(self, settings: dict[str, object], opts: object) -> object:
        raise NotImplementedError

    def on_boot_restore(self, saved: dict[str, object]) -> object:
        raise NotImplementedError


def test_registry_register_get_and_probe() -> None:
    registry = ModuleRegistry([_DummyModule()])
    assert registry.names() == ("dummy",)
    assert registry.get("dummy") is not None
    with pytest.raises(UnavailableError):
        registry.get("missing")
    with pytest.raises(ValueError):
        registry.register(_DummyModule())

    statuses = registry.probe_all(object())  # type: ignore[arg-type]
    assert statuses["dummy"].state == "available"
    info = ModuleInfo.from_module(registry.get("dummy"), statuses["dummy"])
    payload = info.to_dict()
    assert payload["id"] == "dummy"
    assert payload["title"] == "Dummy"
    assert payload["status"] == "available"
    assert payload["reason"] is None
    assert payload["capabilities"] == {"dummy.works": {"unit": None}}


def test_load_config_defaults_valid_and_errors(tmp_path: Path) -> None:
    host = HostSystem(root=tmp_path)
    assert load_config(host) == DaemonConfig()

    write_text(
        tmp_path,
        "/etc/msi-center/config.toml",
        '[daemon]\nlog_level = "debug"\n\n[boot]\nfallback_profile = "balanced"\n',
    )
    config = load_config(host)
    assert config.log_level == "DEBUG"
    assert config.fallback_boot_profile == "balanced"

    write_text(tmp_path, "/etc/msi-center/config.toml", "[daemon\nbroken")
    with pytest.raises(ConfigError):
        load_config(host)

    write_text(tmp_path, "/etc/msi-center/config.toml", '[daemon]\nlog_level = "LOUD"\n')
    with pytest.raises(ConfigError):
        load_config(host)

    write_text(
        tmp_path,
        "/etc/msi-center/config.toml",
        '[boot]\nfallback_profile = "../evil"\n',
    )
    with pytest.raises(ConfigError):
        load_config(host)

    write_text(
        tmp_path,
        "/etc/msi-center/config.toml",
        '[boot]\nfallback_profile = "quiet\\n"\n',
    )
    with pytest.raises(ConfigError):
        load_config(host)

    write_text(
        tmp_path,
        "/etc/msi-center/config.toml",
        '[daemon]\nlog_level = "INFO"\nunknown = 1\n',
    )
    with pytest.raises(ConfigError):
        load_config(host)

    write_text(tmp_path, "/etc/msi-center/config.toml", "[other]\nx = 1\n")
    with pytest.raises(ConfigError):
        load_config(host)


def test_state_store_roundtrip_and_errors(tmp_path: Path) -> None:
    host = HostSystem(root=tmp_path)
    store = StateStore(host)
    assert store.get("missing", {"default": 1}) == {"default": 1}

    store.set("active_profile", "quiet")
    store.set("modules", {"dummy": {"value": 3}})
    state_path = tmp_path / "var/lib/msi-center/state.json"
    assert json.loads(state_path.read_text()) == {
        "active_profile": "quiet",
        "modules": {"dummy": {"value": 3}},
    }

    reloaded = StateStore(host)
    assert reloaded.get("active_profile") == "quiet"
    assert reloaded.get("modules") == {"dummy": {"value": 3}}

    reloaded.delete("active_profile")
    assert StateStore(host).get("active_profile") is None

    write_text(tmp_path, "/var/lib/msi-center/state.json", "not json")
    with pytest.raises(BackendError):
        StateStore(host)

    write_text(tmp_path, "/var/lib/msi-center/state.json", "[1, 2]")
    with pytest.raises(BackendError):
        StateStore(host)


def test_state_store_does_not_diverge_after_write_failure(
    tmp_path: Path, monkeypatch
) -> None:
    import msi_center.core.stores as stores_module

    host = HostSystem(root=tmp_path)
    store = StateStore(host)
    store.set("a", 1)

    def boom(path: Path, content: str) -> None:
        raise BackendError("disk full")

    monkeypatch.setattr(stores_module, "_atomic_write", boom)
    with pytest.raises(BackendError):
        store.set("a", 2)
    assert store.get("a") == 1
    with pytest.raises(BackendError):
        store.delete("a")
    assert store.get("a") == 1


def test_profile_store_builtin_and_custom_crud(tmp_path: Path) -> None:
    host = HostSystem(root=tmp_path)
    store = ProfileStore(host)

    names = [profile["name"] for profile in store.list_profiles()]
    assert names[:3] == ["balanced", "quiet", "max"]
    assert set(BUILTIN_PROFILES) == {"balanced", "quiet", "max"}
    quiet = store.get_profile("quiet")
    assert quiet["builtin"] is True
    assert quiet["modules"] == {}

    saved = store.save_profile("gaming", {"modules": {"dummy": {"value": 7, "enabled": True}}})
    assert saved == {
        "name": "gaming",
        "builtin": False,
        "schema_version": 1,
        "modules": {"dummy": {"value": 7, "enabled": True}},
    }
    assert store.get_profile("gaming") == saved
    assert "gaming" in [profile["name"] for profile in store.list_profiles()]
    reloaded = ProfileStore(host)
    assert reloaded.get_profile("gaming")["modules"] == {"dummy": {"value": 7, "enabled": True}}

    with pytest.raises(ValidationError):
        store.save_profile("quiet", {"modules": {}})
    with pytest.raises(ValidationError):
        store.delete_profile("max")
    store.delete_profile("gaming")
    with pytest.raises(ValidationError):
        store.get_profile("gaming")
    with pytest.raises(ValidationError):
        store.delete_profile("gaming")


@pytest.mark.parametrize("name", ["", "Bad Name", "../evil", "a/b", "x" * 40])
def test_profile_name_validation(tmp_path: Path, name: str) -> None:
    store = ProfileStore(HostSystem(root=tmp_path))
    with pytest.raises(ValidationError):
        store.save_profile(name, {"modules": {}})
    with pytest.raises(ValidationError):
        store.get_profile(name)


def test_profile_store_rejects_malformed_data_and_corrupt_file(tmp_path: Path) -> None:
    host = HostSystem(root=tmp_path)
    store = ProfileStore(host)
    with pytest.raises(ValidationError):
        store.save_profile("bad", {"modules": "nope"})
    with pytest.raises(ValidationError):
        store.save_profile("bad", {"extra": 1, "modules": {}})

    write_text(tmp_path, "/var/lib/msi-center/profiles/broken.toml", "[modules\nbroken")
    with pytest.raises(ValidationError):
        store.get_profile("broken")
    names = [profile["name"] for profile in store.list_profiles()]
    assert "broken" not in names
    assert names[:3] == ["balanced", "quiet", "max"]


@pytest.mark.parametrize("name", ["quiet\n", "quiet\r", "quiet\t"])
def test_profile_names_reject_trailing_control_characters(tmp_path: Path, name: str) -> None:
    store = ProfileStore(HostSystem(root=tmp_path))
    with pytest.raises(ValidationError):
        store.get_profile(name)
    with pytest.raises(ValidationError):
        store.save_profile(name, {"modules": {}})


def test_toml_key_with_newline_is_quoted_and_roundtrips(tmp_path: Path) -> None:
    store = ProfileStore(HostSystem(root=tmp_path))
    saved = store.save_profile("weird", {"modules": {"dummy": {"foo\n": 1}}})
    assert saved["modules"] == {"dummy": {"foo\n": 1}}
    assert ProfileStore(HostSystem(root=tmp_path)).get_profile("weird")["modules"] == {
        "dummy": {"foo\n": 1}
    }


def test_automation_store_roundtrip_and_validation(tmp_path: Path) -> None:
    host = HostSystem(root=tmp_path)
    store = AutomationStore(host)
    assert store.load() == {}

    store.save({"on_ac": "balanced", "on_battery": "quiet"})
    assert store.load() == {"on_ac": "balanced", "on_battery": "quiet"}
    assert AutomationStore(HostSystem(root=tmp_path)).load() == {
        "on_ac": "balanced",
        "on_battery": "quiet",
    }

    with pytest.raises(ValidationError):
        store.save({"unknown_rule": "quiet"})
    with pytest.raises(ValidationError):
        store.save({"on_ac": 5})  # type: ignore[dict-item]

    write_text(
        tmp_path,
        "/var/lib/msi-center/automation.toml",
        'on_ac = "balanced"\nunknown_rule = "quiet"\n',
    )
    with pytest.raises(ValidationError):
        store.load()
    write_text(tmp_path, "/var/lib/msi-center/automation.toml", 'on_ac = "quiet\\n"\n')
    with pytest.raises(ValidationError):
        store.load()
