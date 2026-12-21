"""msi-centered process entry point."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import signal
import sys
from collections.abc import Coroutine, Sequence
from typing import Any

from dbus_fast.aio import MessageBus
from dbus_fast.constants import BusType

from msi_center import __version__
from msi_center.backends.host import HostSystem
from msi_center.core.config import DaemonConfig, load_config
from msi_center.core.errors import MsiCenterError
from msi_center.core.modules import ModuleRegistry
from msi_center.core.service import DaemonService
from msi_center.daemon.constants import BUS_NAME
from msi_center.daemon.events import LogindWatcher, PowerProfilesWatcher, UdevWatcher
from msi_center.daemon.lock import InstanceLock
from msi_center.daemon.polkit import PolkitAuthorizer
from msi_center.daemon.rescan import RescanCoordinator
from msi_center.daemon.server import DaemonBusServer
from msi_center.daemon.telemetry import TelemetryPoller
from msi_center.modules import builtin_modules

_LOGGER = logging.getLogger("msi_center.daemon")
RESTORE_WAIT_TIMEOUT = 15.0
RESTORE_RETRY_INTERVAL = 0.5


def _configure_logging(level: str) -> None:
    numeric = getattr(logging, level, logging.INFO)
    logging.basicConfig(
        level=numeric,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
        force=True,
    )


async def _connect_bus(bus_address: str | None) -> MessageBus:
    if bus_address:
        return await asyncio.wait_for(
            MessageBus(bus_address=bus_address).connect(),
            timeout=10.0,
        )
    return await asyncio.wait_for(
        MessageBus(bus_type=BusType.SYSTEM).connect(),
        timeout=10.0,
    )


async def _run(host: HostSystem, config: DaemonConfig, bus_address: str | None) -> int:
    try:
        bus = await _connect_bus(bus_address)
    except Exception as exc:
        print(f"error: cannot connect to D-Bus: {exc}", file=sys.stderr)
        return 1

    authorizer = PolkitAuthorizer(bus)
    service = DaemonService(
        host=host,
        registry=ModuleRegistry(builtin_modules()),
        authorizer=authorizer,
        config=config,
    )
    coordinator = RescanCoordinator(service)
    server = DaemonBusServer(service, bus=bus, rescan_coordinator=coordinator)
    try:
        await server.start()
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        await coordinator.close()
        return 1

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    background_tasks: set[asyncio.Task[Any]] = set()

    def spawn(coro: Coroutine[Any, Any, Any]) -> None:
        task: asyncio.Task[Any] = asyncio.create_task(coro)
        background_tasks.add(task)

        def _done(done_task: asyncio.Task[Any]) -> None:
            background_tasks.discard(done_task)
            if done_task.cancelled():
                return
            exc = done_task.exception()
            if exc is not None:
                _LOGGER.error(
                    "background task failed",
                    exc_info=(type(exc), exc, exc.__traceback__),
                )

        task.add_done_callback(_done)

    async def _restore_and_evaluate() -> None:
        await service.restore_on_boot(
            wait_timeout=RESTORE_WAIT_TIMEOUT,
            retry_interval=RESTORE_RETRY_INTERVAL,
            evaluate=True,
        )

    async def _resume_and_evaluate() -> None:
        await service.restore_after_resume(
            wait_timeout=RESTORE_WAIT_TIMEOUT,
            retry_interval=RESTORE_RETRY_INTERVAL,
            evaluate=True,
        )

    def schedule_resume() -> None:
        spawn(_resume_and_evaluate())

    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop_event.set)
    if hasattr(signal, "SIGHUP"):
        loop.add_signal_handler(signal.SIGHUP, coordinator.request_background)

    def on_udev_event() -> None:
        loop.call_soon_threadsafe(coordinator.request_background)

    def on_prepare_for_sleep(starting: bool) -> None:
        if starting:
            service.handle_prepare_for_sleep(True)
        else:
            loop.call_soon_threadsafe(schedule_resume)

    watcher = UdevWatcher(on_udev_event)
    watcher.start()
    logind = LogindWatcher(bus, on_prepare_for_sleep)
    try:
        await logind.start()
    except MsiCenterError as exc:
        _LOGGER.warning("logind PrepareForSleep unavailable: %s", exc)

    def on_ppd_profile(profile: str | None) -> None:
        def handle() -> None:
            service.set_ppd_profile(profile)
            spawn(service.evaluate_automation())

        loop.call_soon_threadsafe(handle)

    ppd = PowerProfilesWatcher(bus, on_ppd_profile)
    try:
        initial_ppd = await ppd.start()
    except MsiCenterError as exc:
        _LOGGER.warning("power-profiles-daemon watcher unavailable: %s", exc)
        initial_ppd = None
    if initial_ppd is not None:
        service.set_ppd_profile(initial_ppd)

    poller = TelemetryPoller(service)
    await poller.start()
    spawn(_restore_and_evaluate())
    _LOGGER.info("msi-centered %s started; serving %s", __version__, BUS_NAME)

    exit_code = 0
    stop_task = asyncio.create_task(stop_event.wait())
    disconnect_task = asyncio.create_task(bus.wait_for_disconnect())
    try:
        done, pending = await asyncio.wait(
            {stop_task, disconnect_task},
            return_when=asyncio.FIRST_COMPLETED,
        )
        bus_disconnected = disconnect_task in done and not stop_event.is_set()
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        if bus_disconnected:
            _LOGGER.error("D-Bus connection lost; shutting down")
            exit_code = 1
    finally:
        for task in list(background_tasks):
            task.cancel()
        if background_tasks:
            await asyncio.gather(*background_tasks, return_exceptions=True)
        await poller.stop()
        watcher.stop()
        await coordinator.close()
        try:
            await service.shutdown()
        except Exception:
            _LOGGER.exception("service shutdown hooks failed")
        await server.stop()
        _LOGGER.info("msi-centered stopped")
    return exit_code


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="msi-centered",
        description="MSI Center hardware daemon (single hardware writer)",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.parse_args(argv)

    host = HostSystem.from_env()
    try:
        config = load_config(host)
    except MsiCenterError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    _configure_logging(config.log_level)

    lock = InstanceLock(host)
    try:
        lock.acquire()
    except MsiCenterError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    bus_address = os.environ.get("MSI_CENTER_BUS_ADDRESS", "").strip() or None
    try:
        return asyncio.run(_run(host, config, bus_address))
    except KeyboardInterrupt:
        return 0
    finally:
        lock.release()
