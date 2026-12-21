from __future__ import annotations

import os
import shutil
from pathlib import Path

from msi_test_helpers import write_text

from msi_center.backends.host import HostSystem
from msi_center.backends.legacy import scan_legacy_paths, scan_legacy_udev_rules
from msi_center.clients.cli import main
from msi_center.core.migration import (
    legacy_artifacts,
    reload_udev_rules,
    remove_legacy_artifacts,
)


def test_legacy_artifacts_lists_known_paths(reference_root: Path, healthy_root: Path) -> None:
    host = HostSystem(root=reference_root)
    found = set(legacy_artifacts(host))
    assert found == {
        "/etc/udev/rules.d/99-msi-katana-rgb.rules",
        "/opt/msi-katana-rgb",
        "/usr/local/bin/msi-katana-rgb",
        "/usr/share/applications/msi-katana-rgb.desktop",
    }
    assert legacy_artifacts(HostSystem(root=healthy_root)) == ()


def test_migrate_command_requires_root(monkeypatch, capsys, reference_root: Path) -> None:
    monkeypatch.setenv("MSI_CENTER_SYSFS_ROOT", str(reference_root))
    monkeypatch.setattr(os, "geteuid", lambda: 1000)
    code = main(["migrate-katana-rgb", "--yes"])
    captured = capsys.readouterr()
    assert code == 1
    assert "root" in captured.err.lower()
    assert (reference_root / "etc/udev/rules.d/99-msi-katana-rgb.rules").exists()


def test_migrate_command_confirmation_abort_keeps_files(
    monkeypatch, capsys, reference_root: Path
) -> None:
    monkeypatch.setenv("MSI_CENTER_SYSFS_ROOT", str(reference_root))
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setattr("builtins.input", lambda prompt: "n")
    code = main(["migrate-katana-rgb"])
    captured = capsys.readouterr()
    assert code == 0
    assert "Aborted" in captured.out
    assert (reference_root / "opt/msi-katana-rgb").exists()


def test_migrate_command_removes_only_legacy_artifacts(
    monkeypatch, capsys, reference_root: Path
) -> None:
    monkeypatch.setenv("MSI_CENTER_SYSFS_ROOT", str(reference_root))
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setattr("builtins.input", lambda prompt: "yes")
    unrelated = write_text(
        reference_root,
        "/etc/udev/rules.d/99-other.rules",
        'KERNEL=="hidraw*", ATTRS{idVendor}=="1462", MODE="0666"\n',
    )
    code = main(["migrate-katana-rgb"])
    captured = capsys.readouterr()
    assert code == 0
    assert "Removed" in captured.out
    host = HostSystem(root=reference_root)
    assert not (reference_root / "etc/udev/rules.d/99-msi-katana-rgb.rules").exists()
    assert not (reference_root / "opt/msi-katana-rgb").exists()
    assert not (reference_root / "usr/local/bin/msi-katana-rgb").exists()
    assert not (
        reference_root / "usr/share/applications/msi-katana-rgb.desktop"
    ).exists()
    assert unrelated.exists()
    remaining_rules = scan_legacy_udev_rules(host)
    assert [rule.path for rule in remaining_rules] == ["/etc/udev/rules.d/99-other.rules"]
    assert scan_legacy_paths(host) == ()


def test_migrate_command_reports_nothing_to_do(
    monkeypatch, capsys, healthy_root: Path
) -> None:
    monkeypatch.setenv("MSI_CENTER_SYSFS_ROOT", str(healthy_root))
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    code = main(["migrate-katana-rgb", "--yes"])
    captured = capsys.readouterr()
    assert code == 0
    assert "No legacy" in captured.out


def test_migrate_command_handles_dangling_symlink_and_symlink_to_directory(
    monkeypatch, capsys, reference_root: Path
) -> None:
    monkeypatch.setenv("MSI_CENTER_SYSFS_ROOT", str(reference_root))
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    launcher = reference_root / "usr/local/bin/msi-katana-rgb"
    launcher.unlink()
    launcher.symlink_to(reference_root / "missing-target")

    outside = reference_root / "outside/victim"
    outside.mkdir(parents=True)
    victim = outside / "keep.txt"
    victim.write_text("keep", encoding="utf-8")
    opt = reference_root / "opt/msi-katana-rgb"
    shutil.rmtree(opt)
    opt.symlink_to(outside, target_is_directory=True)

    host = HostSystem(root=reference_root)
    assert "/usr/local/bin/msi-katana-rgb" in legacy_artifacts(host)

    code = main(["migrate-katana-rgb", "--yes"])
    assert code == 0
    assert not launcher.exists() and not launcher.is_symlink()
    assert not opt.exists() and not opt.is_symlink()
    assert victim.exists() and victim.read_text(encoding="utf-8") == "keep"
    assert legacy_artifacts(host) == ()


def test_remove_legacy_artifacts_ignores_unallowlisted_paths(tmp_path: Path) -> None:
    host = HostSystem(root=tmp_path)
    keep = write_text(tmp_path, "/etc/passwd", "root:x:0:0\n")
    assert remove_legacy_artifacts(host, ["/etc/passwd"]) == []
    assert keep.exists()


def test_migrate_confirmation_eof_aborts(monkeypatch, capsys, reference_root: Path) -> None:
    monkeypatch.setenv("MSI_CENTER_SYSFS_ROOT", str(reference_root))
    monkeypatch.setattr(os, "geteuid", lambda: 0)

    def raise_eof(prompt: str) -> str:
        raise EOFError

    monkeypatch.setattr("builtins.input", raise_eof)
    code = main(["migrate-katana-rgb"])
    captured = capsys.readouterr()
    assert code == 0
    assert "Aborted" in captured.out
    assert (reference_root / "etc/udev/rules.d/99-msi-katana-rgb.rules").exists()


def test_reload_udev_rules_runs_both_commands_and_reports_failures() -> None:
    calls: list[list[str]] = []

    class OkResult:
        returncode = 0

    def runner(command: list[str], **kwargs: object) -> OkResult:
        calls.append(command)
        return OkResult()

    assert reload_udev_rules(True, real_root=True, runner=runner) == []
    assert calls == [
        ["udevadm", "control", "--reload-rules"],
        ["udevadm", "trigger", "--subsystem-match=hidraw"],
    ]
    calls.clear()
    assert reload_udev_rules(False, real_root=True, runner=runner) == []
    assert calls == []
    assert reload_udev_rules(True, real_root=False, runner=runner) == []
    assert calls == []

    class FailResult:
        returncode = 1

    def failing_runner(command: list[str], **kwargs: object) -> FailResult:
        if "--reload-rules" in command:
            raise OSError("no udevadm")
        return FailResult()

    warnings = reload_udev_rules(True, real_root=True, runner=failing_runner)
    assert len(warnings) == 2
    assert any("reload-rules" in warning for warning in warnings)
    assert any("trigger" in warning for warning in warnings)
