"""Running apps and the NVIDIA GPU, from a made-up /proc, /sys and nvidia-smi."""

from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from msi_center.backends.host import HostSystem
from msi_center.clients.gui.activity import ActivityReader, App, Gpu, close_app
from msi_center.clients.gui.labels import gpu_line

GPU = "/sys/bus/pci/devices/0000:01:00.0"
QUERY = "12, 1154, 8188, 23.81, NVIDIA GeForce RTX 4070 Laptop GPU\n"
PMON = """\
# gpu         pid   type     sm    mem    enc    dec    jpg    ofa     fb   ccpm    command
# Idx           #    C/G      %      %      %      %      %      %     MB     MB    name
    0         11     G      7      4      -      -      -      -    132      0    firefox
    0         12     G      -      -      -      -      -      -     20      0    firefox
"""


def _write(root: Path, name: str, text: str) -> None:
    path = root / name.lstrip("/")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _process(
    root: Path, pid: int, parent: int, name: str, exe: str, ticks: int = 0, pages: int = 0
) -> None:
    fields = ["S", str(parent)] + ["0"] * 9 + [str(ticks), "0"] + ["0"] * 6 + [str(pid * 10)]
    _write(root, f"/proc/{pid}/stat", f"{pid} ({name}) {' '.join(fields)} 0 0")
    _write(root, f"/proc/{pid}/statm", f"9999 {pages + 50} 50 0 0 0 0")
    link = root / f"proc/{pid}/exe"
    if exe and not link.is_symlink():
        link.symlink_to(exe)


def _total(root: Path, ticks: int) -> None:
    _write(root, "/proc/stat", f"cpu {ticks} 0 0 0 0 0 0 0 0 0\n")


def _gpu(root: Path, *, status: str = "active", control: str = "auto", online: int = 1,
         screen: str = "disconnected") -> None:
    _write(root, f"{GPU}/vendor", "0x10de")
    _write(root, f"{GPU}/class", "0x030000")
    _write(root, f"{GPU}/power/runtime_status", status)
    _write(root, f"{GPU}/power/control", control)
    _write(root, f"{GPU}/drm/card1/card1-eDP-1/status", screen)
    _write(root, "/sys/class/power_supply/ADP1/type", "Mains")
    _write(root, "/sys/class/power_supply/ADP1/online", str(online))


class Smi:
    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, command: list[str]) -> str:
        self.calls += 1
        return PMON if "pmon" in command else QUERY


def _apps(reader: ActivityReader) -> dict[str, App]:
    return {app.name: app for app in reader.read().apps}


def test_processes_of_one_program_are_one_app(tmp_path: Path) -> None:
    _total(tmp_path, 1000)
    _process(tmp_path, 1, 0, "systemd", "/usr/lib/systemd/systemd")
    _process(tmp_path, 11, 1, "firefox", "/usr/lib/firefox/firefox", 100, 10)
    _process(tmp_path, 12, 11, "Web (x) Content", "/usr/lib/firefox/firefox", 50, 5)
    _process(tmp_path, 20, 1, "a-very-long-nam", "/opt/a-very-long-name")
    _process(tmp_path, 30, 2, "kworker/0:1", "")
    reader = ActivityReader(HostSystem(tmp_path), Smi())
    assert _apps(reader)["firefox"].cpu_percent is None  # nothing to compare with yet

    _total(tmp_path, 2000)
    _process(tmp_path, 11, 1, "firefox", "/usr/lib/firefox/firefox", 200, 10)
    _process(tmp_path, 12, 11, "Web (x) Content", "/usr/lib/firefox/firefox", 100, 5)
    apps = _apps(reader)
    assert set(apps) == {"systemd", "firefox", "a-very-long-name", "kworker/0:1"}
    firefox = apps["firefox"]
    assert (firefox.pid, firefox.started) == (11, 110)
    assert firefox.cpu_percent == pytest.approx(15)
    assert firefox.memory == 15 * os.sysconf("SC_PAGE_SIZE")
    assert firefox.own and firefox.processes == 2
    assert firefox.closable and not apps["systemd"].closable


def test_two_windows_of_a_program_are_two_apps(tmp_path: Path) -> None:
    _process(tmp_path, 11, 1, "alacritty", "/usr/bin/alacritty")
    _process(tmp_path, 12, 1, "alacritty", "/usr/bin/alacritty")
    assert len(ActivityReader(HostSystem(tmp_path), Smi()).read().apps) == 2


def test_what_started_this_window_cannot_be_closed(tmp_path: Path) -> None:
    _process(tmp_path, 5, 1, "some-terminal", "/usr/bin/some-terminal")
    _process(tmp_path, os.getpid(), 5, "msi-center-gui", "/usr/bin/python3")
    apps = _apps(ActivityReader(HostSystem(tmp_path), Smi()))
    assert not apps["some-terminal"].closable and not apps["msi-center-gui"].closable


def test_other_users_apps_cannot_be_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _process(tmp_path, 11, 1, "server", "")
    monkeypatch.setattr(os, "getuid", lambda: os.stat(tmp_path).st_uid + 1)
    assert not _apps(ActivityReader(HostSystem(tmp_path), Smi()))["server"].closable


def test_gpu_readings(tmp_path: Path) -> None:
    _gpu(tmp_path)
    _process(tmp_path, 11, 1, "firefox", "/usr/lib/firefox/firefox")
    _process(tmp_path, 12, 11, "GPU", "/usr/lib/firefox/firefox")
    activity = ActivityReader(HostSystem(tmp_path), Smi()).read()
    assert activity.gpu is not None and activity.gpu.percent == 12
    assert gpu_line(activity.gpu) == "RTX 4070: 1.1 of 8 GiB memory, 24 W"
    (firefox,) = activity.apps
    assert (firefox.gpu_percent, firefox.gpu_memory) == (7, 152 * 2**20)


def test_a_sleeping_gpu_is_never_woken(tmp_path: Path) -> None:
    _gpu(tmp_path, status="suspended")
    smi = Smi()
    assert ActivityReader(HostSystem(tmp_path), smi).read().gpu == Gpu(awake=False)
    assert smi.calls == 0


def test_on_battery_the_gpu_may_fall_asleep(tmp_path: Path) -> None:
    _gpu(tmp_path, online=0)
    _process(tmp_path, 11, 1, "steam", "/usr/bin/steam")
    (tmp_path / "proc/11/fd").mkdir()
    (tmp_path / "proc/11/fd/5").symlink_to("/dev/nvidia0")
    smi = Smi()
    gpu = ActivityReader(HostSystem(tmp_path), smi).read().gpu
    assert smi.calls == 0
    assert gpu is not None
    assert gpu_line(gpu) == "The NVIDIA GPU is awake and using battery. Open in steam."


@pytest.mark.parametrize("kind", [{"screen": "connected"}, {"control": "on"}])
def test_a_gpu_that_cannot_sleep_is_read_on_battery(
    tmp_path: Path, kind: dict[str, str]
) -> None:
    _gpu(tmp_path, online=0, **kind)  # type: ignore[arg-type]
    gpu = ActivityReader(HostSystem(tmp_path), Smi()).read().gpu
    assert gpu is not None and gpu.percent == 12


def test_no_nvidia_gpu_or_tool_is_no_reading(tmp_path: Path) -> None:
    smi = Smi()
    assert ActivityReader(HostSystem(tmp_path), smi).read().gpu is None
    assert smi.calls == 0
    _gpu(tmp_path)
    assert ActivityReader(HostSystem(tmp_path), lambda command: "").read().gpu is None


def test_close_asks_only_the_right_process() -> None:
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        fields = Path(f"/proc/{child.pid}/stat").read_text().rpartition(")")[2].split()
        app = App(child.pid, int(fields[19]), "child")
        host = HostSystem()
        assert not close_app(replace(app, started=app.started + 1), host)  # a reused pid
        assert child.poll() is None
        assert close_app(app, host)
        assert child.wait(timeout=10) == -15
        assert not close_app(app, host)
    finally:
        child.kill()
        child.wait()
