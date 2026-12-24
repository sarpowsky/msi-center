"""What keeps this laptop busy: running apps and the NVIDIA GPU (no Qt imports).

Like ``usage``, the GUI reads this itself without privileges. Reading takes long enough
(nvidia-smi alone about 0.2 s) that the GUI does it on a worker thread.
"""

from __future__ import annotations

import os
import signal
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

from msi_center.backends.host import HostSystem

_PCI = "/sys/bus/pci/devices"
_SUPPLIES = "/sys/class/power_supply"
_TIMEOUT = 5.0
# Closing one of these ends the desktop session or breaks it, with everything open in it.
_SESSION = frozenset(
    """
    systemd (sd-pam) dbus-broker dbus-broker-launch dbus-daemon Xorg Xwayland
    gnome-shell gnome-session-binary gnome-session-service kwin_wayland kwin_x11 plasmashell
    ksmserver startplasma-wayland startplasma-x11 xfce4-session xfwm4 cinnamon
    cinnamon-session mutter sway Hyprland niri labwc river wayfire i3 bspwm awesome openbox
    dwm qtile xmonad herbstluftwm picom pipewire pipewire-pulse wireplumber
    """.split()
)


@dataclass(frozen=True)
class App:
    """One program with its child processes of the same program. Memory is in bytes."""

    pid: int
    started: int  # with the pid, names one process even after the pid is reused
    name: str
    cpu_percent: float | None = None  # of the whole processor
    memory: int = 0
    gpu_percent: float = 0.0
    gpu_memory: int = 0
    closable: bool = False
    own: bool = False  # runs as the desktop user
    processes: int = 1


@dataclass(frozen=True)
class Gpu:
    """Without ``memory_total`` the GPU was left alone, so only its state is known."""

    awake: bool
    name: str = ""
    percent: float | None = None
    memory_used: int | None = None
    memory_total: int | None = None
    watts: float | None = None
    on_battery: bool = False
    users: tuple[str, ...] = ()


@dataclass(frozen=True)
class Activity:
    apps: tuple[App, ...] = ()
    gpu: Gpu | None = None


@dataclass
class _Process:
    pid: int
    parent: int
    started: int
    ticks: int
    memory: int
    uid: int
    comm: str
    exe: str
    root: int = field(default=0)


def _run(command: list[str]) -> str:
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=_TIMEOUT,
            check=False,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return result.stdout if result.returncode == 0 else ""


def _number(text: str) -> float | None:
    try:
        return float(text)
    except ValueError:  # "[N/A]" and "-"
        return None


def _stat_fields(text: str) -> tuple[str, list[str]]:
    """The name can hold spaces and brackets, so the last bracket ends it."""
    head, _, rest = text.rpartition(")")
    return head.partition("(")[2], rest.split()


class ActivityReader:
    def __init__(
        self,
        host: HostSystem | None = None,
        run: Callable[[list[str]], str] = _run,
    ) -> None:
        self._host = host or HostSystem.from_env()
        self._run = run
        self._page = os.sysconf("SC_PAGE_SIZE")
        self._total: int | None = None
        self._ticks: dict[tuple[int, int], int] = {}

    def read(self) -> Activity:
        processes = self._processes()
        gpu, loads = self._gpu(processes)
        return Activity(self._apps(processes, loads), gpu)

    # -- processes -------------------------------------------------------------

    def _processes(self) -> dict[int, _Process]:
        found: dict[int, _Process] = {}
        for entry in self._host.listdir("/proc"):
            if not entry.isdigit():
                continue
            folder = self._host.path(f"/proc/{entry}")
            try:
                comm, fields = _stat_fields((folder / "stat").read_text(errors="replace"))
                pages = (folder / "statm").read_text().split()
                process = _Process(
                    pid=int(entry),
                    parent=int(fields[1]),
                    ticks=int(fields[11]) + int(fields[12]),
                    started=int(fields[19]),
                    # Shared libraries would count once for every process of an app.
                    memory=max(int(pages[1]) - int(pages[2]), 0) * self._page,
                    uid=folder.stat().st_uid,
                    comm=comm,
                    exe="",
                )
            except (OSError, ValueError, IndexError):
                continue  # it ended meanwhile
            try:
                process.exe = os.readlink(folder / "exe").removesuffix(" (deleted)")
            except OSError:  # kernel threads and other users
                pass
            found[process.pid] = process
        for process in found.values():
            process.root = self._root(process, found)
        return found

    @staticmethod
    def _root(process: _Process, found: dict[int, _Process]) -> int:
        """The first process of the same program, going up through the parents."""
        seen = {process.pid}
        while True:
            parent = found.get(process.parent)
            if (
                parent is None
                or parent.pid in seen
                or not process.exe
                or (parent.exe, parent.uid) != (process.exe, process.uid)
            ):
                return process.pid
            seen.add(parent.pid)
            process = parent

    def _total_ticks(self) -> int | None:
        fields = (self._host.read_text("/proc/stat") or "").partition("\n")[0].split()
        try:
            return sum(int(item) for item in fields[1:9]) or None
        except ValueError:
            return None

    def _apps(
        self, processes: dict[int, _Process], loads: dict[int, tuple[float, int]]
    ) -> tuple[App, ...]:
        total = self._total_ticks()
        passed = total - self._total if total is not None and self._total is not None else 0
        before, self._ticks = self._ticks, {}
        self._total = total
        kept = self._own_ancestors(processes)
        apps: dict[int, App] = {}
        for process in processes.values():
            key = (process.pid, process.started)
            self._ticks[key] = process.ticks
            cpu = None
            if passed > 0:
                cpu = 100 * max(process.ticks - before.get(key, process.ticks), 0) / passed
            app = apps.get(process.root)
            if app is None:
                root = processes[process.root]
                app = App(
                    root.pid,
                    root.started,
                    _name(root),
                    own=root.uid == os.getuid(),
                    processes=0,
                    closable=root.uid == os.getuid()
                    and root.pid not in kept
                    and root.comm not in _SESSION
                    and _name(root) not in _SESSION,
                )
            load, video = loads.get(process.pid, (0.0, 0))
            apps[process.root] = replace(
                app,
                cpu_percent=app.cpu_percent if cpu is None else (app.cpu_percent or 0.0) + cpu,
                memory=app.memory + process.memory,
                processes=app.processes + 1,
                gpu_percent=app.gpu_percent + load,
                gpu_memory=app.gpu_memory + video,
            )
        return tuple(apps.values())

    @staticmethod
    def _own_ancestors(processes: dict[int, _Process]) -> set[int]:
        """This window and what started it, such as the desktop or a terminal."""
        kept: set[int] = set()
        process = processes.get(os.getpid())
        while process is not None and process.pid not in kept:
            kept |= {process.pid, process.root}
            process = processes.get(process.parent)
        return kept

    # -- NVIDIA GPU ------------------------------------------------------------

    def _gpu(
        self, processes: dict[int, _Process]
    ) -> tuple[Gpu | None, dict[int, tuple[float, int]]]:
        """Never wake a sleeping GPU, and on battery do not keep it from falling asleep.

        nvidia-smi does both. A GPU that drives a screen or may not sleep is always awake,
        so asking it costs nothing.
        """
        device = self._nvidia_device()
        if device is None:
            return None, {}
        if self._host.read_text(f"{device}/power/runtime_status") == "suspended":
            return Gpu(awake=False), {}
        sleeps = self._host.read_text(f"{device}/power/control") == "auto"
        if sleeps and self._on_battery() and not self._drives_screen(device):
            return Gpu(awake=True, on_battery=True, users=self._gpu_users(processes)), {}
        answer = self._run(
            [
                "nvidia-smi",
                f"--id={device.rpartition('/')[2]}",
                "--query-gpu=utilization.gpu,memory.used,memory.total,power.draw,name",
                "--format=csv,noheader,nounits",
            ]
        )
        values = [item.strip() for item in answer.strip().split(",", 4)]
        if len(values) != 5:
            return None, {}
        percent, used, total, watts = (_number(item) for item in values[:4])
        gpu = Gpu(
            awake=True,
            name=values[4],
            percent=percent,
            memory_used=None if used is None else int(used * 2**20),
            memory_total=None if total is None else int(total * 2**20),
            watts=watts,
        )
        return gpu, self._gpu_loads()

    def _nvidia_device(self) -> str | None:
        for name in self._host.listdir(_PCI):
            device = f"{_PCI}/{name}"
            if self._host.read_text(f"{device}/vendor") == "0x10de" and (
                self._host.read_text(f"{device}/class") or ""
            ).startswith("0x03"):
                return device
        return None

    def _drives_screen(self, device: str) -> bool:
        return any(
            self._host.read_text(f"{device}/drm/{card}/{port}/status") == "connected"
            for card in self._host.listdir(f"{device}/drm")
            for port in self._host.listdir(f"{device}/drm/{card}")
            if port.startswith("card")
        )

    def _on_battery(self) -> bool:
        online = [
            self._host.read_int(f"{_SUPPLIES}/{name}/online")
            for name in self._host.listdir(_SUPPLIES)
            if self._host.read_text(f"{_SUPPLIES}/{name}/type") == "Mains"
        ]
        return bool(online) and not any(online)

    def _gpu_users(self, processes: dict[int, _Process]) -> tuple[str, ...]:
        """The user's apps that hold the GPU open; other users' files are not readable."""
        names = set()
        for process in processes.values():
            if process.uid != os.getuid():
                continue
            folder = self._host.path(f"/proc/{process.pid}/fd")
            try:
                files = [os.readlink(item.path) for item in os.scandir(folder)]
            except OSError:
                continue
            if any(name.removeprefix("/dev/nvidia").isdigit() for name in files):
                names.add(_name(processes[process.root]))
        return tuple(sorted(names, key=str.lower))

    def _gpu_loads(self) -> dict[int, tuple[float, int]]:
        """Load and graphics memory of each process. The columns depend on the driver."""
        columns: list[str] = []
        loads: dict[int, tuple[float, int]] = {}
        for line in self._run(["nvidia-smi", "pmon", "-c", "1", "-s", "um"]).splitlines():
            if line.startswith("#"):
                columns = columns or line[1:].split()
                continue
            row = dict(zip(columns, line.split(), strict=False))
            if not row.get("pid", "").isdigit():
                continue
            load, video = _number(row.get("sm", "")), _number(row.get("fb", ""))
            loads[int(row["pid"])] = (load or 0.0, int((video or 0) * 2**20))
        return loads


def _name(process: _Process) -> str:
    """The kernel cuts names after 15 characters; the program file has the whole name."""
    program = Path(process.exe).name
    return program if program.startswith(process.comm) else process.comm


def close_app(app: App, host: HostSystem | None = None) -> bool:
    """Ask the app to close (SIGTERM). False when it had already ended."""
    host = host or HostSystem.from_env()
    try:
        handle = os.pidfd_open(app.pid)
    except ProcessLookupError:
        return False
    try:
        # The handle keeps pointing at one process, so check that it is the right one.
        _comm, fields = _stat_fields(host.read_text(f"/proc/{app.pid}/stat") or "")
        if len(fields) < 20 or fields[19] != str(app.started):
            return False
        signal.pidfd_send_signal(handle, signal.SIGTERM)
    except ProcessLookupError:
        return False
    finally:
        os.close(handle)
    return True
