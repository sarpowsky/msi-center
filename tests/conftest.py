from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from msi_daemon_thread import DaemonThreadHandle
from msi_test_helpers import build_healthy_root, build_reference_root
from msi_trivial_module import RecordingAuthorizer

from msi_center.backends.host import HostSystem
from msi_center.clients.dbus_client import DaemonClient
from msi_center.clients.gui.activity import Activity, ActivityReader
from msi_center.core.modules import ModuleRegistry
from msi_center.core.service import DaemonService


@pytest.fixture(autouse=True)
def _no_real_activity(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """A shown Dashboard must not list this computer's apps or start nvidia-smi."""
    if request.module.__name__ != "test_activity":
        monkeypatch.setattr(ActivityReader, "read", lambda self: Activity())


@pytest.fixture
def reference_root(tmp_path: Path) -> Path:
    return build_reference_root(tmp_path / "reference")


@pytest.fixture
def healthy_root(tmp_path: Path) -> Path:
    return build_healthy_root(tmp_path / "healthy")


@pytest.fixture
def private_bus(tmp_path: Path) -> Iterator[str]:
    socket_path = tmp_path / "msi-center-test-bus.sock"
    proc = subprocess.Popen(
        [
            "dbus-daemon",
            "--session",
            f"--address=unix:path={socket_path}",
            "--nofork",
            "--print-address",
        ],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert proc.stdout is not None
        address = proc.stdout.readline().strip()
        assert address, "dbus-daemon did not print an address"
        yield address
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


async def _wait_for_daemon(
    bus_address: str,
    proc: subprocess.Popen[str],
    timeout: float,
) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    last_error: Exception | None = None
    while loop.time() < deadline:
        if proc.poll() is not None:
            stderr = proc.stderr.read() if proc.stderr is not None else ""
            raise RuntimeError(f"daemon exited with {proc.returncode}: {stderr}")
        try:
            client = await DaemonClient.connect(bus_address, timeout=0.5)
            try:
                await client.get_info()
                return
            finally:
                await client.close()
        except Exception as exc:
            last_error = exc
            await asyncio.sleep(0.05)
    raise RuntimeError(f"daemon did not become ready: {last_error}")


@pytest.fixture
def daemon_factory(private_bus: str) -> Iterator[Callable[..., subprocess.Popen[str]]]:
    processes: list[subprocess.Popen[str]] = []

    def start(
        root: Path,
        *,
        bus_address: str | None = None,
        extra_env: dict[str, str] | None = None,
        timeout: float = 8.0,
    ) -> subprocess.Popen[str]:
        address = bus_address or private_bus
        env = os.environ.copy()
        env["MSI_CENTER_BUS_ADDRESS"] = address
        env["MSI_CENTER_SYSFS_ROOT"] = str(root)
        if extra_env:
            env.update(extra_env)
        proc = subprocess.Popen(
            [sys.executable, "-m", "msi_center.daemon"],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        processes.append(proc)
        try:
            asyncio.run(_wait_for_daemon(address, proc, timeout))
        except Exception:
            if proc.poll() is None:
                proc.terminate()
            raise
        return proc

    yield start

    for proc in processes:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        for pipe in (proc.stdout, proc.stderr):
            if pipe is not None:
                pipe.close()
    # Give the private bus a moment to process disconnects cleanly.
    time.sleep(0.01)


@pytest.fixture
def daemon_thread_factory(
    private_bus: str,
) -> Iterator[Callable[..., DaemonThreadHandle]]:
    handles: list[DaemonThreadHandle] = []

    def start(
        root: Path,
        modules: list[Any] | None = None,
        config: Any | None = None,
    ) -> DaemonThreadHandle:
        service = DaemonService(
            host=HostSystem(root=root),
            registry=ModuleRegistry(modules or []),
            authorizer=RecordingAuthorizer(),
            config=config,
        )
        handle = DaemonThreadHandle(service, private_bus)
        handle.start()
        handles.append(handle)
        return handle

    yield start

    for handle in handles:
        handle.stop()
