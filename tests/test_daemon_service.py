from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from msi_test_helpers import KERNEL_RELEASE, write_text
from msi_trivial_module import RecordingAuthorizer, TrivialModule

from msi_center.backends.host import HostSystem
from msi_center.core.doctor import build_doctor_report, doctor_dict
from msi_center.core.errors import (
    NotAuthorizedError,
    UnavailableError,
    ValidationError,
)
from msi_center.core.modules import ModuleRegistry, ModuleStatus
from msi_center.core.service import DaemonService
from msi_center.core.snapshot import collect_snapshot, status_dict


class _UnavailableModule(TrivialModule):
    name = "unavailable_mod"

    def __init__(self) -> None:
        super().__init__(available=False)


def _make_service(
    root: Path,
    *,
    authorizer: RecordingAuthorizer | None = None,
    signals: list[tuple[str, tuple[Any, ...]]] | None = None,
    modules: list[Any] | None = None,
) -> tuple[DaemonService, RecordingAuthorizer, list[tuple[str, tuple[Any, ...]]]]:
    host = HostSystem(root=root)
    auth = authorizer or RecordingAuthorizer()
    recorded: list[tuple[str, tuple[Any, ...]]] = signals if signals is not None else []
    registry = ModuleRegistry(modules if modules is not None else [TrivialModule()])
    service = DaemonService(
        host=host,
        registry=registry,
        authorizer=auth,
        signal_sink=lambda name, args: recorded.append((name, args)),
    )
    return service, auth, recorded


def test_info_modules_schema_state_status_and_doctor(reference_root: Path) -> None:
    service, _, _ = _make_service(reference_root)

    info = service.get_info()
    assert info["api_version"] == "1"
    assert info["daemon_version"] == "1.0.0"
    assert info["product_name"] == "Katana 15 B12VGK"
    assert info["board_name"] == "MS-1585"
    assert info["profile"] == "MS-1585"
    assert info["kernel_release"] == KERNEL_RELEASE

    modules = service.list_modules()
    assert len(modules) == 1
    trivial = modules[0]
    assert trivial["id"] == "trivial"
    assert trivial["title"] == "Trivial Test Module"
    assert trivial["status"] == "available"
    assert trivial["reason"] is None
    assert trivial["capabilities"] == {"trivial.works": {"unit": None}}
    assert trivial["requires"] == []
    assert trivial["provides_ui"] is False

    schema = service.get_schema("trivial")
    assert [item["key"] for item in schema["settings"]] == ["value", "enabled", "ec_curve"]
    assert service.get_state("trivial") == {"value": 5, "enabled": False, "ec_curve": []}
    assert service.get_all_states() == {
        "trivial": {"value": 5, "enabled": False, "ec_curve": []}
    }

    host = HostSystem(root=reference_root)
    snapshot = collect_snapshot(host)
    assert service.get_status() == {**status_dict(snapshot), "api_version": "1"}
    assert service.doctor() == doctor_dict(build_doctor_report(snapshot), snapshot)
    assert "dump" in service.doctor(include_dump=True)

    with pytest.raises(UnavailableError):
        service.get_schema("missing")
    with pytest.raises(UnavailableError):
        service.get_state("missing")
    with pytest.raises(UnavailableError):
        asyncio.run(service.apply("missing", {"value": 1}, None, ":1.1"))


def test_apply_validates_authorizes_applies_persists_and_signals(reference_root: Path) -> None:
    service, auth, signals = _make_service(reference_root)

    result = asyncio.run(service.apply("trivial", {"value": 9}, {"save": True}, ":1.42"))

    assert auth.calls == [("org.msicenter.apply", ":1.42")]
    assert result == {
        "module": "trivial",
        "requested": {"value": 9},
        "applied": {"value": 9},
        "read_back": {"value": 9, "enabled": False, "ec_curve": []},
        "verification": "read_back",
        "warnings": [],
        "errors": [],
    }
    assert service.get_state("trivial")["value"] == 9

    state = json.loads((reference_root / "var/lib/msi-center/state.json").read_text())
    assert state["modules"]["trivial"] == {"value": 9}

    assert len(signals) == 1
    name, args = signals[0]
    assert name == "ModuleStateChanged"
    assert args[0] == "trivial"
    assert json.loads(args[1]) == {"value": 9, "enabled": False, "ec_curve": []}

    asyncio.run(service.apply("trivial", {"enabled": True}, None, ":1.43"))
    assert service.get_state("trivial") == {"value": 9, "enabled": True, "ec_curve": []}
    state = json.loads((reference_root / "var/lib/msi-center/state.json").read_text())
    assert state["modules"]["trivial"] == {"value": 9, "enabled": True}


def test_apply_denied_has_no_mutation_and_no_signal(reference_root: Path) -> None:
    service, auth, signals = _make_service(
        reference_root,
        authorizer=RecordingAuthorizer(allowed=False),
    )
    with pytest.raises(NotAuthorizedError, match="polkit action denied"):
        asyncio.run(service.apply("trivial", {"value": 9}, None, ":1.42"))
    assert auth.calls == [("org.msicenter.apply", ":1.42")]
    assert service.get_state("trivial")["value"] == 5
    assert signals == []
    assert not (reference_root / "var/lib/msi-center/state.json").exists()


def test_apply_rejects_invalid_patch_options_and_empty_patch_before_auth(
    reference_root: Path,
) -> None:
    service, auth, signals = _make_service(reference_root)

    with pytest.raises(ValidationError):
        asyncio.run(service.apply("trivial", {"value": 1000}, None, ":1.1"))
    with pytest.raises(ValidationError):
        asyncio.run(service.apply("trivial", {"nope": 1}, None, ":1.1"))
    with pytest.raises(ValidationError):
        asyncio.run(service.apply("trivial", {"value": 1}, {"save": "yes"}, ":1.1"))
    with pytest.raises(ValidationError):
        asyncio.run(service.apply("trivial", {}, None, ":1.1"))
    assert auth.calls == []
    assert signals == []
    assert service.get_state("trivial")["value"] == 5


def test_experimental_setting_uses_experimental_polkit_action(reference_root: Path) -> None:
    service, auth, signals = _make_service(reference_root)
    result = asyncio.run(service.apply("trivial", {"ec_curve": [1, 2]}, None, ":1.7"))
    assert auth.calls == [("org.msicenter.experimental", ":1.7")]
    assert result["applied"] == {"ec_curve": [1, 2]}
    assert len(signals) == 1

    denied_service, denied_auth, denied_signals = _make_service(
        reference_root,
        authorizer=RecordingAuthorizer(denied_actions={"org.msicenter.experimental"}),
    )
    with pytest.raises(NotAuthorizedError):
        asyncio.run(denied_service.apply("trivial", {"ec_curve": [3]}, None, ":1.8"))
    assert denied_auth.calls == [("org.msicenter.experimental", ":1.8")]
    assert denied_signals == []
    assert denied_service.get_state("trivial")["ec_curve"] == []


def test_unavailable_module_is_hidden_from_apply_but_listed_with_reason(
    reference_root: Path,
) -> None:
    service, auth, signals = _make_service(
        reference_root,
        modules=[_UnavailableModule()],
    )
    modules = service.list_modules()
    assert modules[0]["status"] == "unavailable"
    assert modules[0]["reason"] == "hardware_missing"
    with pytest.raises(UnavailableError, match="unavailable"):
        asyncio.run(service.apply("unavailable_mod", {"value": 1}, None, ":1.1"))
    assert auth.calls == []
    assert signals == []


def test_probe_failure_becomes_unavailable_status(reference_root: Path) -> None:
    class BrokenModule(TrivialModule):
        name = "broken"

        def probe(self, ctx: object) -> ModuleStatus:
            raise RuntimeError("boom")

    service, _, _ = _make_service(reference_root, modules=[BrokenModule()])
    modules = service.list_modules()
    assert modules[0]["status"] == "unavailable"
    assert modules[0]["reason"] == "probe_failed: boom"


def test_profile_crud_and_apply_profile(reference_root: Path) -> None:
    service, auth, signals = _make_service(reference_root)

    names = [profile["name"] for profile in service.list_profiles()]
    assert names == ["balanced", "quiet", "max"]
    assert service.get_profile("quiet")["builtin"] is True

    saved = asyncio.run(
        service.save_profile("gaming", {"modules": {"trivial": {"value": 7}}}, ":1.5")
    )
    assert saved == {
        "name": "gaming",
        "builtin": False,
        "schema_version": 1,
        "modules": {"trivial": {"value": 7}},
    }
    assert auth.calls == [("org.msicenter.profiles", ":1.5")]
    assert "gaming" in [profile["name"] for profile in service.list_profiles()]

    with pytest.raises(ValidationError):
        asyncio.run(service.save_profile("quiet", {"modules": {}}, ":1.5"))
    with pytest.raises(UnavailableError):
        asyncio.run(
            service.save_profile("bad", {"modules": {"missing": {"value": 1}}}, ":1.5")
        )
    with pytest.raises(ValidationError):
        asyncio.run(
            service.save_profile("bad", {"modules": {"trivial": {"value": 1000}}}, ":1.5")
        )

    applied = asyncio.run(service.apply_profile("gaming", None, ":1.6"))
    assert auth.calls[-1] == ("org.msicenter.apply", ":1.6")
    assert applied["profile"] == "gaming"
    assert applied["results"]["trivial"]["applied"] == {"value": 7}
    assert applied["warnings"] == []
    assert applied["errors"] == []
    assert service.get_state("trivial")["value"] == 7
    assert ("ActiveProfileChanged", ("gaming",)) in signals
    state = json.loads((reference_root / "var/lib/msi-center/state.json").read_text())
    assert state["active_profile"] == "gaming"
    assert state["modules"]["trivial"]["value"] == 7

    quiet_result = asyncio.run(service.apply_profile("quiet", None, ":1.6"))
    assert quiet_result["profile"] == "quiet"
    assert quiet_result["results"] == {}
    assert quiet_result["errors"] == []
    assert any("no applicable settings" in warning for warning in quiet_result["warnings"])
    assert ("ActiveProfileChanged", ("quiet",)) not in signals

    with pytest.raises(ValidationError):
        asyncio.run(service.apply_profile("does_not_exist", None, ":1.6"))

    deleted = asyncio.run(service.delete_profile("gaming", ":1.5"))
    assert deleted == {"deleted": "gaming"}
    assert auth.calls[-1] == ("org.msicenter.profiles", ":1.5")
    with pytest.raises(ValidationError):
        asyncio.run(service.delete_profile("quiet", ":1.5"))


def test_apply_profile_with_experimental_setting_requires_extra_action(
    reference_root: Path,
) -> None:
    service, auth, _ = _make_service(reference_root)
    asyncio.run(
        service.save_profile(
            "tuned",
            {"modules": {"trivial": {"ec_curve": [1, 2], "value": 4}}},
            ":1.5",
        )
    )
    auth.calls.clear()
    result = asyncio.run(service.apply_profile("tuned", None, ":1.6"))
    assert auth.calls == [
        ("org.msicenter.apply", ":1.6"),
        ("org.msicenter.experimental", ":1.6"),
    ]
    assert result["results"]["trivial"]["applied"] == {"ec_curve": [1, 2], "value": 4}

    denied_service, denied_auth, _ = _make_service(
        reference_root,
        authorizer=RecordingAuthorizer(denied_actions={"org.msicenter.experimental"}),
    )
    with pytest.raises(NotAuthorizedError):
        asyncio.run(denied_service.apply_profile("tuned", None, ":1.7"))
    assert denied_auth.calls == [
        ("org.msicenter.apply", ":1.7"),
        ("org.msicenter.experimental", ":1.7"),
    ]
    assert denied_service.get_state("trivial")["ec_curve"] == []


def test_apply_profile_uses_fixed_order(reference_root: Path) -> None:
    order: list[str] = []

    class OrderedModule(TrivialModule):
        def __init__(self, module_name: str) -> None:
            super().__init__()
            self.name = module_name

        def apply(self, patch: Any, options: Any) -> Any:
            order.append(self.name)
            return super().apply(patch, options)

    modules = [
        OrderedModule("lighting"),
        OrderedModule("performance"),
        OrderedModule("battery"),
        OrderedModule("custom"),
    ]
    service, _, _ = _make_service(reference_root, modules=modules)
    asyncio.run(
        service.save_profile(
            "ordered",
            {
                "modules": {
                    "lighting": {"value": 1},
                    "custom": {"value": 2},
                    "battery": {"value": 3},
                    "performance": {"value": 4},
                }
            },
            ":1.5",
        )
    )
    asyncio.run(service.apply_profile("ordered", None, ":1.6"))
    assert order == ["performance", "battery", "lighting", "custom"]


def test_auto_switch_and_boot_restore_persistence(reference_root: Path) -> None:
    service, auth, _ = _make_service(reference_root)
    assert service.get_auto_switch() == {}
    assert service.get_boot_restore() == {"profile": None, "modules": {}}

    rules = asyncio.run(
        service.set_auto_switch({"on_ac": "balanced", "on_battery": "quiet"}, ":1.9")
    )
    assert rules == {"on_ac": "balanced", "on_battery": "quiet"}
    assert auth.calls[-1] == ("org.msicenter.apply", ":1.9")
    assert service.get_auto_switch() == {"on_ac": "balanced", "on_battery": "quiet"}
    assert (reference_root / "var/lib/msi-center/automation.toml").is_file()

    with pytest.raises(ValidationError):
        asyncio.run(service.set_auto_switch({"bad": "quiet"}, ":1.9"))

    restore = asyncio.run(
        service.set_boot_restore(
            {"profile": "quiet", "modules": {"trivial": {"value": 3}}},
            ":1.9",
        )
    )
    assert restore == {"profile": "quiet", "modules": {"trivial": {"value": 3}}}
    assert service.get_boot_restore() == restore

    reloaded, _, _ = _make_service(reference_root)
    assert reloaded.get_auto_switch() == {"on_ac": "balanced", "on_battery": "quiet"}
    assert reloaded.get_boot_restore() == restore

    with pytest.raises(ValidationError):
        asyncio.run(
            reloaded.set_boot_restore({"profile": "../evil", "modules": {}}, ":1.9")
        )
    with pytest.raises(UnavailableError):
        asyncio.run(
            reloaded.set_boot_restore(
                {"profile": None, "modules": {"missing": {"value": 1}}},
                ":1.9",
            )
        )


def test_rescan_emits_device_changed_only_when_snapshot_changes(reference_root: Path) -> None:
    service, _, signals = _make_service(reference_root)
    assert service.get_status()["device"]["product_name"] == "Katana 15 B12VGK"

    first = service.rescan()
    assert first["changed"] is False
    assert signals == []

    write_text(reference_root, "/sys/class/dmi/id/product_name", "Katana 15 B12VGK MAX\n")
    second = service.rescan()
    assert second["changed"] is True
    assert ("DeviceChanged", ()) in signals
    assert service.get_status()["device"]["product_name"] == "Katana 15 B12VGK MAX"

    third = service.rescan()
    assert third["changed"] is False
    assert signals.count(("DeviceChanged", ())) == 1


def test_prepare_for_sleep_plumbing_rescans_only_on_resume(reference_root: Path) -> None:
    service, _, signals = _make_service(reference_root)
    write_text(reference_root, "/sys/class/dmi/id/product_name", "After Resume\n")
    assert service.handle_prepare_for_sleep(True) is None
    assert signals == []
    result = service.handle_prepare_for_sleep(False)
    assert result is not None and result["changed"] is True
    assert ("DeviceChanged", ()) in signals


def test_rescan_ignores_volatile_sensor_and_battery_changes(reference_root: Path) -> None:
    service, _, signals = _make_service(reference_root)
    write_text(reference_root, "/sys/class/hwmon/hwmon7/temp1_input", "70000\n")
    write_text(reference_root, "/sys/class/power_supply/BAT1/capacity", "50\n")
    write_text(reference_root, "/sys/class/hwmon/hwmon4/fan1_input", "4500\n")
    result = service.rescan()
    assert result["changed"] is False
    assert signals == []


def test_save_profile_and_boot_restore_gate_experimental_settings(
    reference_root: Path,
) -> None:
    denied, denied_auth, _ = _make_service(
        reference_root,
        authorizer=RecordingAuthorizer(denied_actions={"org.msicenter.experimental"}),
    )

    with pytest.raises(NotAuthorizedError):
        asyncio.run(
            denied.save_profile(
                "tuned_denied",
                {"modules": {"trivial": {"ec_curve": [1, 2]}}},
                ":1.5",
            )
        )
    assert denied_auth.calls == [
        ("org.msicenter.profiles", ":1.5"),
        ("org.msicenter.experimental", ":1.5"),
    ]
    with pytest.raises(ValidationError):
        denied.get_profile("tuned_denied")

    denied_auth.calls.clear()
    with pytest.raises(NotAuthorizedError):
        asyncio.run(
            denied.set_boot_restore(
                {"profile": None, "modules": {"trivial": {"ec_curve": [1, 2]}}},
                ":1.9",
            )
        )
    assert denied_auth.calls == [
        ("org.msicenter.apply", ":1.9"),
        ("org.msicenter.experimental", ":1.9"),
    ]
    assert denied.get_boot_restore() == {"profile": None, "modules": {}}

    allowed, allowed_auth, _ = _make_service(reference_root)
    saved = asyncio.run(
        allowed.save_profile(
            "tuned_ok",
            {"modules": {"trivial": {"ec_curve": [1, 2]}}},
            ":1.5",
        )
    )
    assert saved["modules"] == {"trivial": {"ec_curve": [1, 2]}}
    assert allowed_auth.calls == [
        ("org.msicenter.profiles", ":1.5"),
        ("org.msicenter.experimental", ":1.5"),
    ]
    allowed_auth.calls.clear()
    restore = asyncio.run(
        allowed.set_boot_restore(
            {"profile": "quiet", "modules": {"trivial": {"ec_curve": [1, 2]}}},
            ":1.9",
        )
    )
    assert restore == {
        "profile": "quiet",
        "modules": {"trivial": {"ec_curve": [1, 2]}},
    }
    assert allowed_auth.calls == [
        ("org.msicenter.apply", ":1.9"),
        ("org.msicenter.experimental", ":1.9"),
    ]


def test_auto_switch_requires_existing_profiles_and_boot_restore_profile(
    reference_root: Path,
) -> None:
    service, auth, _ = _make_service(reference_root)
    with pytest.raises(ValidationError):
        asyncio.run(service.set_auto_switch({"on_ac": "no_such_profile"}, ":1.9"))
    assert auth.calls == []

    with pytest.raises(ValidationError):
        asyncio.run(
            service.set_boot_restore({"profile": "no_such_profile", "modules": {}}, ":1.9")
        )
    assert auth.calls == []


def test_apply_profile_skips_unknown_and_unavailable_modules_with_warnings(
    reference_root: Path,
) -> None:
    from msi_center.core.modules import ApplyResult
    from msi_center.core.stores import ProfileStore

    class OnProfileOnly(TrivialModule):
        def apply(self, patch: Any, options: Any) -> ApplyResult:
            raise AssertionError("apply_profile must call on_profile()")

        def on_profile(self, settings: Any, options: Any) -> ApplyResult:
            for key, value in settings.items():
                self._state[key] = value
            return ApplyResult(
                module=self.name,
                requested=dict(settings),
                applied=dict(settings),
                read_back=dict(self._state),
                verification="read_back",
            )

    ProfileStore(HostSystem(root=reference_root)).save_profile(
        "mixed",
        {
            "modules": {
                "missing": {"value": 1},
                "unavailable_mod": {"value": 1},
                "trivial": {"value": 6},
            }
        },
    )
    service, auth, signals = _make_service(
        reference_root,
        modules=[OnProfileOnly(), _UnavailableModule()],
    )
    result = asyncio.run(service.apply_profile("mixed", None, ":1.6"))
    assert result["results"]["trivial"]["applied"] == {"value": 6}
    assert result["errors"] == []
    assert any("missing" in warning for warning in result["warnings"])
    assert any("unavailable_mod" in warning for warning in result["warnings"])
    assert ("ActiveProfileChanged", ("mixed",)) in signals
    assert auth.calls == [("org.msicenter.apply", ":1.6")]
    assert service.get_state("trivial")["value"] == 6


def test_partial_apply_records_state_and_total_profile_failure_does_not_switch(
    reference_root: Path,
) -> None:
    from msi_center.core.modules import ApplyResult

    class PartialModule(TrivialModule):
        def apply(self, patch: Any, options: Any) -> ApplyResult:
            result = super().apply(patch, options)
            return ApplyResult(
                module=self.name,
                requested=dict(patch),
                applied=dict(patch),
                read_back=result.read_back,
                verification="write_ack",
                warnings=("partial warning",),
                errors=("partial failure",),
            )

    service, _, signals = _make_service(reference_root, modules=[PartialModule()])
    result = asyncio.run(service.apply("trivial", {"value": 9}, None, ":1.1"))
    assert result["applied"] == {"value": 9}
    assert result["errors"] == ["partial failure"]
    state = json.loads((reference_root / "var/lib/msi-center/state.json").read_text())
    assert state["modules"]["trivial"]["value"] == 9
    assert any(name == "ModuleStateChanged" for name, _ in signals)

    asyncio.run(service.save_profile("failing", {"modules": {"trivial": {"value": 8}}}, ":1.5"))
    signals.clear()
    profile_result = asyncio.run(service.apply_profile("failing", None, ":1.6"))
    assert profile_result["errors"] == ["trivial: partial failure"]
    assert profile_result["warnings"] == ["partial warning"]
    assert "active_profile" not in json.loads(
        (reference_root / "var/lib/msi-center/state.json").read_text()
    )
    assert not any(name == "ActiveProfileChanged" for name, _ in signals)


def test_apply_rechecks_module_availability_after_authorization(reference_root: Path) -> None:
    class SocketAuthorizer:
        def __init__(self) -> None:
            self.on_check: Any = None
            self.calls: list[tuple[str, str]] = []

        async def check(self, action: str, sender: str) -> bool:
            self.calls.append((action, sender))
            if self.on_check is not None:
                self.on_check()
            return True

    authorizer = SocketAuthorizer()
    host = HostSystem(root=reference_root)
    service = DaemonService(
        host=host,
        registry=ModuleRegistry([TrivialModule()]),
        authorizer=authorizer,
    )
    authorizer.on_check = lambda: service._statuses.__setitem__(
        "trivial", ModuleStatus(state="unavailable", reason="disconnected")
    )
    with pytest.raises(UnavailableError):
        asyncio.run(service.apply("trivial", {"value": 9}, None, ":1.1"))
    assert authorizer.calls == [("org.msicenter.apply", ":1.1")]
    assert service.get_state("trivial")["value"] == 5
    assert not (reference_root / "var/lib/msi-center/state.json").exists()


def test_apply_runs_blocking_module_io_off_the_event_loop_thread(
    reference_root: Path,
) -> None:
    import threading

    class ThreadRecordingModule(TrivialModule):
        def __init__(self) -> None:
            super().__init__()
            self.apply_thread_id: int | None = None

        def apply(self, patch: Any, options: Any) -> Any:
            self.apply_thread_id = threading.get_ident()
            return super().apply(patch, options)

    module = ThreadRecordingModule()
    service, _, _ = _make_service(reference_root, modules=[module])
    caller_thread = threading.get_ident()
    asyncio.run(service.apply("trivial", {"value": 3}, None, ":1.1"))
    assert module.apply_thread_id is not None
    assert module.apply_thread_id != caller_thread
