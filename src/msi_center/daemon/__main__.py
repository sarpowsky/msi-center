"""Allow running ``python -m msi_center.daemon``."""

from __future__ import annotations

from msi_center.daemon.main import main

if __name__ == "__main__":
    raise SystemExit(main())
