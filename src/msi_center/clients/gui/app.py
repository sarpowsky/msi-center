"""Entry point for the MSI Center PyQt6 application.

PyQt6 is imported lazily so ``--version`` and a missing optional GUI dependency
produce a clean error instead of a raw traceback.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence

from msi_center import __version__


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="msi-center-gui",
        description="MSI Center desktop application",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    parser.parse_args(argv)

    try:
        from PyQt6.QtWidgets import QApplication, QMessageBox
    except ImportError:
        print(
            "error: PyQt6 is required for msi-center-gui; install it "
            "(e.g. pacman -S python-pyqt6 or pip install 'msi-center[gui]')",
            file=sys.stderr,
        )
        return 1

    from msi_center.clients.gui.bridge import (
        BridgeLightingController,
        BridgeModuleController,
        BridgeProfilesController,
        DaemonGuiBridge,
    )
    from msi_center.clients.gui.window import MainWindow

    app = QApplication(sys.argv[:1])
    app.setStyle("Fusion")
    app.setApplicationName("MSI Center")
    app.setApplicationVersion(__version__)
    app.setDesktopFileName("msi-center")

    bus_address = os.environ.get("MSI_CENTER_BUS_ADDRESS", "").strip() or None
    bridge = DaemonGuiBridge(bus_address=bus_address)
    module_controllers: dict[str, object] = {}
    module_states: dict[str, dict[str, object]] = {}
    module_schemas: dict[str, dict[str, object]] = {}
    try:
        bridge.start()
        modules = bridge.list_modules().result(timeout=10.0)
        present_ids = {module.get("id") for module in modules}
        has_lighting = "lighting" in present_ids
        lighting_state = (
            bridge.get_state("lighting").result(timeout=10.0) if has_lighting else None
        )
        for module_id in (
            "performance",
            "battery",
            "system_controls",
            "fan_thermal",
            "system",
        ):
            if module_id not in present_ids:
                continue
            module_controllers[module_id] = BridgeModuleController(bridge, module_id)
            module_states[module_id] = bridge.get_state(module_id).result(timeout=10.0)
            if module_id != "system":
                module_schemas[module_id] = bridge.get_schema(module_id).result(timeout=10.0)
    except Exception as exc:
        QMessageBox.critical(
            None,
            "MSI Center",
            "Failed to connect to msi-centered daemon:\n"
            f"{exc}\n\nStart it with: sudo systemctl enable --now msi-centered",
        )
        bridge.close()
        return 1

    lighting_controller = BridgeLightingController(bridge) if has_lighting else None
    profiles_controller = BridgeProfilesController(bridge)
    window = MainWindow(
        modules,
        lighting_controller,
        lighting_state,
        module_controllers=module_controllers,
        module_states=module_states,
        module_schemas=module_schemas,
        profiles_controller=profiles_controller,
    )
    window.show()
    try:
        return int(app.exec())
    finally:
        bridge.close()


if __name__ == "__main__":
    raise SystemExit(main())
