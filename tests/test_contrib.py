from __future__ import annotations

import re
import shutil
import subprocess
import tomllib
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
CONTRIB = REPO_ROOT / "contrib"


def _active_lines(path: Path) -> list[str]:
    lines: list[str] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        stripped = raw.strip()
        if stripped and not stripped.startswith(("#", ";")):
            lines.append(stripped)
    return lines


def test_systemd_unit_hardening_and_paths() -> None:
    unit = _active_lines(CONTRIB / "msi-centered.service")
    assert "ExecStart=/usr/bin/msi-centered" in unit
    assert "ExecReload=/bin/kill -HUP $MAINPID" in unit
    assert "Type=dbus" in unit
    assert "BusName=org.msicenter.Daemon" in unit
    assert "RuntimeDirectory=msi-center" in unit
    assert "StateDirectory=msi-center" in unit
    assert "NoNewPrivileges=yes" in unit
    assert "ProtectHome=yes" in unit
    assert "ProtectSystem=strict" in unit
    assert "CapabilityBoundingSet=CAP_SYS_PTRACE" in unit
    assert "SupplementaryGroups=systemd-journal" in unit
    assert [line for line in unit if line.startswith("DeviceAllow=")] == [
        "DeviceAllow=char-hidraw rw"
    ]
    assert any(
        line.startswith("ReadWritePaths=")
        and "/var/lib/msi-center" in line
        and "/run/msi-center" in line
        for line in unit
    )
    # These two would break sysfs writes / /dev/hidraw* access.
    assert not any(
        line.startswith(("ProtectKernelTunables=", "PrivateDevices=")) for line in unit
    )


def test_polkit_policy_actions_and_defaults() -> None:
    root = ET.parse(CONTRIB / "org.msicenter.policy").getroot()
    actions = {action.attrib["id"]: action for action in root.findall("action")}
    assert set(actions) == {
        "org.msicenter.apply",
        "org.msicenter.profiles",
        "org.msicenter.experimental",
    }
    for action_id in ("org.msicenter.apply", "org.msicenter.profiles"):
        defaults = actions[action_id].find("defaults")
        assert defaults is not None
        assert defaults.findtext("allow_active") == "yes"
        assert defaults.findtext("allow_any") == "no"
        assert defaults.findtext("allow_inactive") == "auth_admin"
        message = actions[action_id].findtext("message")
        assert message

    experimental = actions["org.msicenter.experimental"].find("defaults")
    assert experimental is not None
    assert experimental.findtext("allow_active") == "auth_admin_keep"
    assert experimental.findtext("allow_any") == "no"


def test_dbus_policy_udev_rule_and_config_example() -> None:
    root = ET.parse(CONTRIB / "org.msicenter.conf").getroot()
    root_policy = root.find("policy[@user='root']")
    assert root_policy is not None
    assert root_policy.find("allow[@own='org.msicenter.Daemon']") is not None
    default_policy = root.find("policy[@context='default']")
    assert default_policy is not None
    allow_call = default_policy.find(
        "allow[@send_destination='org.msicenter.Daemon']"
        "[@send_type='method_call']"
        "[@send_interface='org.msicenter.Daemon1']"
    )
    assert allow_call is not None
    assert (
        default_policy.find("allow[@receive_sender='org.msicenter.Daemon']") is not None
    )

    udev_lines = _active_lines(CONTRIB / "70-msi-center.rules")
    udev = "\n".join(udev_lines)
    assert 'TAG+="uaccess"' in udev
    assert all("0666" not in line for line in udev_lines)
    assert 'idVendor}=="1462"' in udev

    config = tomllib.loads((CONTRIB / "config.toml").read_text(encoding="utf-8"))
    assert config["daemon"]["log_level"] == "INFO"
    assert config["boot"]["fallback_profile"] == ""


def test_systemd_unit_passes_systemd_analyze_verify(tmp_path: Path) -> None:
    analyze = shutil.which("systemd-analyze")
    if analyze is None:
        pytest.skip("systemd-analyze not installed")
    unit_text = (CONTRIB / "msi-centered.service").read_text(encoding="utf-8")
    unit_text = re.sub(
        r"^ExecStart=.*$",
        "ExecStart=/bin/true",
        unit_text,
        flags=re.MULTILINE,
    )
    unit_path = tmp_path / "msi-centered.service"
    unit_path.write_text(unit_text, encoding="utf-8")
    result = subprocess.run(
        [analyze, "verify", str(unit_path)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
