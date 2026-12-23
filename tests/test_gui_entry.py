from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def _run_python(code: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = str(REPO_ROOT / "src") + (
        os.pathsep + existing if existing else ""
    )
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    return subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
        check=False,
    )


def test_gui_entrypoint_version_works_without_importing_pyqt6() -> None:
    result = _run_python(
        "from msi_center.clients.gui.app import main\n"
        "import sys\n"
        "sys.modules['PyQt6'] = None\n"
        "raise SystemExit(main(['--version']))\n"
    )
    assert result.returncode == 0, result.stderr
    assert "msi-center-gui 1.2.0" in result.stdout


def test_gui_entrypoint_missing_pyqt6_prints_install_hint() -> None:
    result = _run_python(
        "from msi_center.clients.gui.app import main\n"
        "import sys\n"
        "sys.modules['PyQt6'] = None\n"
        "sys.modules['PyQt6.QtWidgets'] = None\n"
        "raise SystemExit(main([]))\n"
    )
    assert result.returncode == 1
    assert "PyQt6 is required" in result.stderr
    assert "Traceback" not in result.stderr
