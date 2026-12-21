from __future__ import annotations

import io
import json
import tomllib
from pathlib import Path

from msi_center.clients.cli import main
from msi_center.core.errors import BackendError
from msi_center.modules.battery import BatteryModule
from msi_center.modules.lighting import LightingModule
from msi_center.modules.performance import PerformanceModule
from msi_center.modules.system import SystemModule


class FakeTransport:
    def __init__(self, fail: bool = False) -> None:
        self.packets: list[bytes] = []
        self.closed = False
        self.fail = fail

    def send_feature_report(self, data: bytes) -> int:
        if self.fail:
            raise BackendError("lighting HID write failed")
        self.packets.append(bytes(data))
        return len(data)

    def close(self) -> None:
        self.closed = True


def _run(
    monkeypatch,
    capsys,
    bus_address: str,
    argv: list[str],
    *,
    stdin: str | None = None,
) -> tuple[int, str, str]:
    monkeypatch.setenv("MSI_CENTER_BUS_ADDRESS", bus_address)
    if stdin is not None:
        monkeypatch.setattr("sys.stdin", io.StringIO(stdin))
    code = main(argv)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _daemon(
    healthy_root: Path,
    daemon_thread_factory,
    transport: FakeTransport | None = None,
) -> FakeTransport:
    fake_transport = transport or FakeTransport()
    daemon_thread_factory(
        healthy_root,
        modules=[
            LightingModule(transport_factory=lambda vid, pid: fake_transport),
            PerformanceModule(),
            BatteryModule(),
            SystemModule(),
        ],
    )
    return fake_transport


def test_profile_cli_list_show_save_apply_export_import_delete(
    monkeypatch,
    capsys,
    private_bus: str,
    healthy_root: Path,
    tmp_path: Path,
    daemon_thread_factory,
) -> None:
    transport = _daemon(healthy_root, daemon_thread_factory)

    code, out, err = _run(monkeypatch, capsys, private_bus, ["profile", "list", "--json"])
    assert code == 0 and err == ""
    profiles = json.loads(out)
    assert [item["name"] for item in profiles] == ["balanced", "quiet", "max"]
    assert all(item["schema_version"] == 1 for item in profiles)

    code, out, err = _run(monkeypatch, capsys, private_bus, ["profile", "list"])
    assert code == 0 and err == ""
    assert "balanced" in out and "quiet" in out and "max" in out

    source = tmp_path / "gaming.toml"
    source.write_text(
        "schema_version = 1\n\n"
        "[modules.performance]\n"
        'shift_mode = "turbo"\n'
        "cooler_boost = true\n\n"
        "[modules.battery]\n"
        "charge_limit = 70\n\n"
        "[modules.lighting]\n"
        'effect = "steady"\n'
        "colors = [[0, 0, 255]]\n"
        "zone_mask = 15\n",
        encoding="utf-8",
    )
    code, out, err = _run(
        monkeypatch, capsys, private_bus, ["profile", "save", "gaming", str(source), "--json"]
    )
    assert code == 0 and err == ""
    saved = json.loads(out)
    assert saved["name"] == "gaming"
    assert saved["schema_version"] == 1
    assert saved["modules"]["performance"]["shift_mode"] == "turbo"

    code, out, err = _run(
        monkeypatch, capsys, private_bus, ["profile", "show", "gaming", "--json"]
    )
    assert code == 0 and err == ""
    shown = json.loads(out)
    assert shown["builtin"] is False
    assert shown["modules"]["battery"] == {"charge_limit": 70}

    code, out, err = _run(monkeypatch, capsys, private_bus, ["profile", "show", "gaming"])
    assert code == 0 and err == ""
    assert "gaming" in out
    assert "schema_version: 1" in out
    assert "performance:" in out
    assert "shift_mode: turbo" in out

    code, out, err = _run(
        monkeypatch, capsys, private_bus, ["profile", "apply", "gaming", "--json"]
    )
    assert code == 0 and err == ""
    applied = json.loads(out)
    assert applied["profile"] == "gaming"
    assert applied["errors"] == []
    assert applied["results"]["performance"]["applied"] == {
        "shift_mode": "turbo",
        "cooler_boost": True,
    }
    assert applied["results"]["battery"]["applied"] == {"charge_limit": 70}
    assert applied["results"]["lighting"]["verification"] == "write_ack"
    assert transport.packets
    assert (
        healthy_root / "sys/devices/platform/msi-ec/shift_mode"
    ).read_text().strip() == "turbo"

    code, out, err = _run(monkeypatch, capsys, private_bus, ["profile", "list"])
    assert code == 0 and err == ""
    assert "gaming (custom, active)" in out

    exported_path = tmp_path / "exported.toml"
    code, out, err = _run(
        monkeypatch,
        capsys,
        private_bus,
        ["profile", "export", "gaming", "--output", str(exported_path)],
    )
    assert code == 0 and err == ""
    exported = tomllib.loads(exported_path.read_text(encoding="utf-8"))
    assert exported["schema_version"] == 1
    assert exported["modules"]["performance"]["shift_mode"] == "turbo"

    code, out, err = _run(
        monkeypatch, capsys, private_bus, ["profile", "export", "gaming"]
    )
    assert code == 0 and err == ""
    assert tomllib.loads(out)["modules"]["lighting"]["effect"] == "steady"

    code, out, err = _run(
        monkeypatch,
        capsys,
        private_bus,
        ["profile", "import", "imported", str(exported_path)],
    )
    assert code == 0 and err == ""
    assert "imported" in out

    code, out, err = _run(
        monkeypatch, capsys, private_bus, ["profile", "show", "imported", "--json"]
    )
    assert code == 0 and err == ""
    assert json.loads(out)["modules"]["performance"]["shift_mode"] == "turbo"

    code, out, err = _run(
        monkeypatch, capsys, private_bus, ["profile", "delete", "gaming"]
    )
    assert code == 0 and err == ""
    assert "gaming" in out

    code, out, err = _run(monkeypatch, capsys, private_bus, ["profile", "show", "gaming"])
    assert code == 1
    assert "error:" in err


def test_profile_cli_save_from_stdin_and_apply_errors_exit_nonzero(
    monkeypatch,
    capsys,
    private_bus: str,
    healthy_root: Path,
    daemon_thread_factory,
) -> None:
    failing_transport = FakeTransport(fail=True)
    _daemon(healthy_root, daemon_thread_factory, failing_transport)

    code, out, err = _run(
        monkeypatch,
        capsys,
        private_bus,
        ["profile", "save", "fromstdin"],
        stdin='schema_version = 1\n[modules.performance]\nshift_mode = "sport"\n',
    )
    assert code == 0 and err == ""

    code, out, err = _run(
        monkeypatch,
        capsys,
        private_bus,
        ["profile", "save", "broken"],
        stdin="not toml [",
    )
    assert code == 1 and "error:" in err

    code, out, err = _run(
        monkeypatch,
        capsys,
        private_bus,
        [
            "profile",
            "save",
            "badlighting",
        ],
        stdin=(
            'schema_version = 1\n[modules.lighting]\n'
            'effect = "off"\nzone_mask = 15\n'
        ),
    )
    assert code == 0 and err == ""

    code, out, err = _run(
        monkeypatch,
        capsys,
        private_bus,
        ["profile", "apply", "badlighting"],
    )
    assert code == 1
    assert "error:" in err
    assert "lighting HID write failed" in err

    code, out, err = _run(
        monkeypatch,
        capsys,
        private_bus,
        ["profile", "apply", "does-not-exist"],
    )
    assert code == 1 and "error:" in err

    code, out, err = _run(
        monkeypatch,
        capsys,
        private_bus,
        ["profile", "save", "quiet", "-"],
        stdin="schema_version = 1\n",
    )
    assert code == 1 and "error:" in err


def test_automation_and_restore_cli_commands(
    monkeypatch,
    capsys,
    private_bus: str,
    healthy_root: Path,
    daemon_thread_factory,
) -> None:
    from msi_test_helpers import write_text

    from msi_center.backends.host import HostSystem
    from msi_center.core.stores import ProfileStore

    write_text(
        healthy_root,
        "/etc/msi-center/config.toml",
        '[boot]\nfallback_profile = "balanced"\n',
    )
    store = ProfileStore(HostSystem(root=healthy_root))
    store.save_profile("gaming", {"modules": {"performance": {"shift_mode": "turbo"}}})
    store.save_profile("low", {"modules": {"performance": {"shift_mode": "eco"}}})
    daemon_thread_factory(
        healthy_root, modules=[PerformanceModule(), BatteryModule(), SystemModule()]
    )

    code, out, err = _run(monkeypatch, capsys, private_bus, ["automation", "show", "--json"])
    assert code == 0 and err == ""
    assert json.loads(out) == {}

    code, out, err = _run(
        monkeypatch,
        capsys,
        private_bus,
        [
            "automation",
            "set",
            "--on-ac",
            "gaming",
            "--on-battery",
            "low",
            "--ppd-power-saver",
            "low",
            "--json",
        ],
    )
    assert code == 0 and err == ""
    rules = json.loads(out)
    assert rules == {
        "on_ac": "gaming",
        "on_battery": "low",
        "on_ppd_profile": {"power-saver": "low"},
    }
    code, out, _ = _run(monkeypatch, capsys, private_bus, ["automation", "show", "--json"])
    assert json.loads(out) == rules

    # Patch semantics: only provided options change; existing rules are preserved.
    code, out, _ = _run(
        monkeypatch,
        capsys,
        private_bus,
        ["automation", "set", "--on-ac", "low", "--json"],
    )
    assert code == 0
    patched = json.loads(out)
    assert patched["on_ac"] == "low"
    assert patched["on_battery"] == "low"
    assert patched["on_ppd_profile"] == {"power-saver": "low"}

    code, out, _ = _run(
        monkeypatch, capsys, private_bus, ["automation", "set", "--clear", "--json"]
    )
    assert code == 0
    assert json.loads(out) == {}

    code, out, _ = _run(monkeypatch, capsys, private_bus, ["restore", "show", "--json"])
    assert code == 0
    assert json.loads(out) == {"profile": "balanced", "modules": {}}

    code, out, _ = _run(
        monkeypatch,
        capsys,
        private_bus,
        [
            "restore",
            "set",
            "--profile",
            "gaming",
            "--modules",
            '{"battery": {"charge_limit": 70}}',
            "--json",
        ],
    )
    assert code == 0 and err == ""
    restore = json.loads(out)
    assert restore == {
        "profile": "gaming",
        "modules": {"battery": {"charge_limit": 70}},
    }

    code, out, _ = _run(monkeypatch, capsys, private_bus, ["restore", "status", "--json"])
    assert code == 0
    status = json.loads(out)
    assert status["state"] in {"idle", "applied", "degraded"}

    code, out, _ = _run(monkeypatch, capsys, private_bus, ["restore", "clear", "--json"])
    assert code == 0
    assert json.loads(out) == {"profile": "balanced", "modules": {}}
    code, out, _ = _run(monkeypatch, capsys, private_bus, ["restore", "show", "--json"])
    assert json.loads(out) == {"profile": "balanced", "modules": {}}

    code, out, err = _run(
        monkeypatch,
        capsys,
        private_bus,
        ["restore", "set", "--profile", "gaming", "--modules", "not-json"],
    )
    assert code == 1 and "error:" in err


def test_profile_cli_export_refuses_overwrite_without_force_and_partial_apply_header(
    monkeypatch,
    capsys,
    private_bus: str,
    healthy_root: Path,
    tmp_path: Path,
    daemon_thread_factory,
) -> None:
    from msi_center.backends.host import HostSystem
    from msi_center.core.stores import ProfileStore

    failing_transport = FakeTransport(fail=True)
    _daemon(healthy_root, daemon_thread_factory, failing_transport)
    ProfileStore(HostSystem(root=healthy_root)).save_profile(
        "partial",
        {
            "modules": {
                "performance": {"shift_mode": "turbo"},
                "lighting": {"effect": "off", "zone_mask": 15},
            }
        },
    )
    _ = tmp_path

    code, out, err = _run(
        monkeypatch, capsys, private_bus, ["profile", "apply", "partial"]
    )
    assert code == 1
    assert "Applied with errors" in out
    assert "Apply failed" not in out
    assert "lighting HID write failed" in err

    target = tmp_path / "exists.toml"
    target.write_text("keep me", encoding="utf-8")
    code, out, err = _run(
        monkeypatch,
        capsys,
        private_bus,
        ["profile", "export", "partial", "--output", str(target)],
    )
    assert code == 1
    assert "error:" in err
    assert target.read_text(encoding="utf-8") == "keep me"

    code, out, err = _run(
        monkeypatch,
        capsys,
        private_bus,
        ["profile", "export", "partial", "--output", str(target), "--force"],
    )
    assert code == 0 and err == ""
    assert "schema_version = 1" in target.read_text(encoding="utf-8")

    code, out, err = _run(
        monkeypatch, capsys, private_bus, ["profile", "list"]
    )
    assert code == 0
    assert "balanced" in out
