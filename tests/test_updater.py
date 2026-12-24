from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from msi_center.clients import updater

SRCINFO = "pkgbase = msi-center\n\tpkgver = 1.3.0\n\tmakedepends = python-build\n"


class Commands:
    """Stands in for pacman, makepkg and pkexec; nothing is run."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.owner = (0, "msi-center")
        self.srcinfo = (0, SRCINFO)
        self.missing = (0, "")
        self.build = (0, "")
        self.install = (0, "")

    def __call__(self, command: list[str], folder: Path) -> tuple[int, str]:
        self.calls.append(command)
        if command[:2] == ["pacman", "-Qoq"]:
            return self.owner
        if command[:2] == ["pacman", "-T"]:
            return self.missing
        if command[:2] == ["makepkg", "--printsrcinfo"]:
            assert (folder / "PKGBUILD").read_bytes() == b"content"
            return self.srcinfo
        if command[0] == "makepkg":
            if self.build[0] == 0:
                (folder / "msi-center-1.3.0-1-any.pkg.tar.zst").touch()
                (folder / "msi-center-1.3.0-1-any.pkg.tar.zst.sig").touch()
            return self.build
        assert command[0] == "pkexec"
        assert Path(command[-1]).name == "msi-center-1.3.0-1-any.pkg.tar.zst"
        assert Path(command[-1]).exists()
        return self.install

    @property
    def asked_for_password(self) -> bool:
        return any(call[0] == "pkexec" for call in self.calls)


@pytest.fixture
def commands(monkeypatch: pytest.MonkeyPatch) -> Commands:
    fake = Commands()
    monkeypatch.setattr(updater, "_run", fake)
    monkeypatch.setattr(updater, "_fetch", lambda url: b"content")
    return fake


@pytest.mark.parametrize(
    ("tag", "expected"),
    [("v1.2.1", None), ("v1.2.0", None), ("v1.2.2", "1.2.2"), ("v1.10.0", "1.10.0")],
)
def test_newer_release_compares_numbers(
    monkeypatch: pytest.MonkeyPatch, tag: str, expected: str | None
) -> None:
    monkeypatch.setattr(updater, "_fetch", lambda url: json.dumps({"tag_name": tag}).encode())
    assert updater.newer_release("1.2.1") == expected


@pytest.mark.parametrize("answer", [b"no json", b"{}", b"[]", b'{"tag_name": "v1/../x"}'])
def test_unusable_answers_are_refused(monkeypatch: pytest.MonkeyPatch, answer: bytes) -> None:
    monkeypatch.setattr(updater, "_fetch", lambda url: answer)
    with pytest.raises(updater.UpdateError):
        updater.newer_release("1.2.1")


def test_no_network_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*args: Any, **kwargs: Any) -> None:
        raise TimeoutError("timed out")

    monkeypatch.setattr(updater.urllib.request, "urlopen", fail)
    with pytest.raises(updater.UpdateError, match="could not be reached"):
        updater.newer_release("1.2.1")


def test_install_builds_then_asks_for_the_password(commands: Commands) -> None:
    steps: list[str] = []
    updater.install_release("1.3.0", steps.append)
    assert steps == ["Preparing 1.3.0…", "Installing 1.3.0…"]
    assert commands.calls[-1][0] == "pkexec"


@pytest.mark.parametrize(
    ("field", "result", "message"),
    [
        ("owner", (1, "error: No package owns"), "not installed with pacman"),
        ("srcinfo", (0, SRCINFO.replace("1.3.0", "1.2.9")), "not for version 1.3.0"),
        ("missing", (127, "python-build"), "--asdeps python-build"),
        ("build", (1, "One or more files did not pass the validity check!"), "validity check"),
    ],
)
def test_problems_stop_before_the_password_prompt(
    commands: Commands, field: str, result: tuple[int, str], message: str
) -> None:
    setattr(commands, field, result)
    with pytest.raises(updater.UpdateError, match=message):
        updater.install_release("1.3.0", lambda text: None)
    assert not commands.asked_for_password


def test_closing_the_window_stops_before_the_password_prompt(commands: Commands) -> None:
    with pytest.raises(updater.UpdateCancelled):
        updater.install_release("1.3.0", lambda text: None, lambda: True)
    assert not commands.asked_for_password


def test_password_prompt_and_pacman_results(commands: Commands) -> None:
    commands.install = (126, "")
    with pytest.raises(updater.UpdateCancelled):
        updater.install_release("1.3.0", lambda text: None)
    commands.install = (127, "Not authorized")
    with pytest.raises(updater.UpdateError, match="not authorized"):
        updater.install_release("1.3.0", lambda text: None)
    commands.install = (1, "error: unable to lock database")
    with pytest.raises(updater.UpdateError, match="unable to lock database"):
        updater.install_release("1.3.0", lambda text: None)


def test_commands_use_the_system_python(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("PYTHONPATH", "/somewhere")
    monkeypatch.setenv("VIRTUAL_ENV", "/venv")
    code, output = updater._run(["env"], tmp_path)
    assert code == 0
    assert "PYTHONPATH" not in output and "VIRTUAL_ENV" not in output
    assert f"PKGDEST={tmp_path}" in output
