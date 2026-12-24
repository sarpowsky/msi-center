"""Finds a newer GitHub release and installs it as a pacman package (no Qt).

Runs as the desktop user. Only the final ``pacman -U`` is privileged, through pkexec, so
the daemon needs no network access and no new D-Bus method. The PKGBUILD comes from the
release tag and pins the checksum of the source tarball, which makepkg verifies.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import tempfile
import urllib.request
from collections.abc import Callable
from pathlib import Path

from msi_center import __version__

REPOSITORY = "sarpowsky/msi-center"
RELEASES_URL = f"https://github.com/{REPOSITORY}/releases"
_LATEST_URL = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
_RAW_URL = f"https://raw.githubusercontent.com/{REPOSITORY}"
_PACKAGE = "msi-center"
_FILES = ("PKGBUILD", "msi-center.install")
_TIMEOUT = 15.0
_MAX_BYTES = 1024 * 1024
_TAG = re.compile(r"v(\d+)\.(\d+)\.(\d+)")
# The daemon still runs the old code after the upgrade. A daemon that fails to restart
# does not make the installation a failure.
_INSTALL_SCRIPT = (
    'pacman -U --noconfirm -- "$1" || exit 1\n'
    "systemctl try-restart msi-centered.service || true"
)


class UpdateError(Exception):
    """A message for the user."""


class UpdateCancelled(Exception):
    """The user closed the password prompt or the window."""


def _fetch(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": _PACKAGE})
    try:
        with urllib.request.urlopen(request, timeout=_TIMEOUT) as response:
            data: bytes = response.read(_MAX_BYTES + 1)
    except OSError as exc:  # URLError, HTTPError and timeouts
        raise UpdateError(f"GitHub could not be reached: {exc}") from exc
    if len(data) > _MAX_BYTES:
        raise UpdateError("GitHub sent an unexpectedly large answer.")
    return data


def _numbers(tag: str) -> tuple[int, ...]:
    match = _TAG.fullmatch(tag)
    if match is None:
        raise UpdateError(f"The latest release has an unknown version: {tag[:40]!r}")
    return tuple(int(part) for part in match.groups())


def newer_release(current: str = __version__) -> str | None:
    """The version of the latest published release, if it is newer than this one."""
    try:
        tag = str(json.loads(_fetch(_LATEST_URL))["tag_name"])
    except (ValueError, KeyError, TypeError) as exc:
        raise UpdateError("GitHub sent an answer that could not be read.") from exc
    return tag[1:] if _numbers(tag) > _numbers(f"v{current}") else None


def _environment(folder: Path) -> dict[str, str]:
    """The system Python and tools, not those of a virtual environment or pyenv."""
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("PYTHON") and key != "VIRTUAL_ENV"
    }
    env["PATH"] = "/usr/bin:/bin:/usr/bin/core_perl"
    env["LC_ALL"] = "C.UTF-8"
    for name in ("PKGDEST", "SRCDEST", "BUILDDIR", "LOGDEST"):
        env[name] = str(folder)
    return env


def _run(command: list[str], folder: Path) -> tuple[int, str]:
    """Output goes to a file: a closed pipe could stop pacman halfway."""
    log = folder / "output.log"
    try:
        with log.open("wb") as stream:
            code = subprocess.run(
                command,
                cwd=folder,
                env=_environment(folder),
                stdin=subprocess.DEVNULL,
                stdout=stream,
                stderr=subprocess.STDOUT,
                check=False,
            ).returncode
    except FileNotFoundError as exc:
        raise UpdateError(f"{command[0]} is not installed.") from exc
    return code, log.read_text(encoding="utf-8", errors="replace").strip()


def _tail(output: str) -> str:
    return "\n".join(output.splitlines()[-8:])


def _require_package(folder: Path, version: str) -> None:
    """Updating is only right when the running program is the pacman package."""
    try:
        code, owner = _run(["pacman", "-Qoq", str(Path(__file__).resolve())], folder)
    except UpdateError:
        code, owner = 1, ""
    if code != 0 or owner != _PACKAGE:
        raise UpdateError(
            f"Version {version} is available, but this copy was not installed with pacman. "
            f"Get the new version from {RELEASES_URL}"
        )


def _build(folder: Path, version: str) -> Path:
    for name in _FILES:
        url = f"{_RAW_URL}/v{version}/packaging/arch/{name}"
        (folder / name).write_bytes(_fetch(url))
    code, info = _run(["makepkg", "--printsrcinfo"], folder)
    if code != 0:
        raise UpdateError(f"The package description could not be read.\n\n{_tail(info)}")
    fields = [line.strip().partition(" = ") for line in info.splitlines()]
    if ("pkgver", " = ", version) not in fields:
        raise UpdateError(f"The package description is not for version {version}.")
    needed = [value for key, _, value in fields if key == "makedepends"]
    code, missing = _run(["pacman", "-T", *needed], folder)
    if code != 0:
        packages = shlex.join(missing.split())
        raise UpdateError(
            "Packages needed to build the update are missing. Install them, then try "
            f"again:\n\nsudo pacman -S --needed --asdeps {packages}"
        )
    # pacman -U resolves the runtime dependencies; CI already ran the tests.
    code, output = _run(["makepkg", "--nodeps", "--nocheck", "--noconfirm"], folder)
    built = [
        path
        for path in folder.glob(f"{_PACKAGE}-{version}-*.pkg.tar*")
        if path.suffix != ".sig"
    ]
    if code != 0 or len(built) != 1:
        raise UpdateError(f"The update could not be built.\n\n{_tail(output)}")
    return built[0]


def install_release(
    version: str,
    progress: Callable[[str], None],
    cancelled: Callable[[], bool] = lambda: False,
) -> None:
    """Build the released package and install it after the system password prompt."""
    with tempfile.TemporaryDirectory(prefix="msi-center-update-") as name:
        folder = Path(name)
        _require_package(folder, version)
        progress(f"Preparing {version}…")
        package = _build(folder, version)
        if cancelled():
            raise UpdateCancelled
        progress(f"Installing {version}…")
        code, output = _run(
            ["pkexec", "/bin/sh", "-c", _INSTALL_SCRIPT, "sh", str(package)], folder
        )
        if code == 126:  # the prompt was closed
            raise UpdateCancelled
        if code == 127:
            raise UpdateError(f"The update was not authorized.\n\n{_tail(output)}")
        if code != 0:
            raise UpdateError(f"The update could not be installed.\n\n{_tail(output)}")
