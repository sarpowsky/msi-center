"""Allow running ``python -m msi_center``."""

from __future__ import annotations

from msi_center.clients.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
