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
        from PyQt6.QtWidgets import QApplication
    except ImportError:
        print(
            "error: PyQt6 is required for msi-center-gui; install it "
            "(e.g. pacman -S python-pyqt6 or pip install 'msi-center[gui]')",
            file=sys.stderr,
        )
        return 1

    from msi_center.clients.gui.session import Session
    from msi_center.clients.gui.theme import apply_theme
    from msi_center.clients.gui.window import MainWindow

    app = QApplication(sys.argv[:1])
    apply_theme(app)
    app.setApplicationName("MSI Center")
    app.setApplicationVersion(__version__)
    app.setDesktopFileName("msi-center")

    bus_address = os.environ.get("MSI_CENTER_BUS_ADDRESS", "").strip() or None
    window = MainWindow()
    session = Session(window, bus_address)
    session.connect_now()
    window.show()
    try:
        return int(app.exec())
    finally:
        session.close()


if __name__ == "__main__":
    raise SystemExit(main())
