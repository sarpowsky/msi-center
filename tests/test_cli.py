from __future__ import annotations

import json
from pathlib import Path

import pytest

from msi_center.clients.cli import main


def _run(
    monkeypatch,
    capsys,
    bus_address: str,
    argv: list[str],
) -> tuple[int, str, str]:
    monkeypatch.setenv("MSI_CENTER_BUS_ADDRESS", bus_address)
    code = main(argv)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_status_json(
    monkeypatch, capsys, private_bus: str, reference_root: Path, daemon_factory
) -> None:
    daemon_factory(reference_root)
    code, out, err = _run(monkeypatch, capsys, private_bus, ["status", "--json"])
    assert code == 0
    assert err == ""
    payload = json.loads(out)
    assert payload["board_profile"] == "MS-1585"
    assert payload["device"]["product_name"] == "Katana 15 B12VGK"
    assert payload["batteries"][0]["name"] == "BAT1"
    assert payload["fans"][0]["value"] == 3582
    assert payload["fans"][0]["unit"] == "RPM"
    assert "TOPSECRET" not in out


def test_status_text(
    monkeypatch, capsys, private_bus: str, reference_root: Path, daemon_factory
) -> None:
    daemon_factory(reference_root)
    code, out, err = _run(monkeypatch, capsys, private_bus, ["status"])
    assert code == 0
    assert err == ""
    assert "MSI Center 1.1.0" in out
    assert "Device: Micro-Star International Co., Ltd. Katana 15 B12VGK (MS-1585)" in out
    assert "Profile: MS-1585" in out
    assert "Temperatures:" in out
    assert "coretemp/Package id 0: 55°C" in out
    assert "Fans:" in out
    assert "msi_wmi_platform/fan1: 3582 RPM" in out
    assert "Battery:" in out
    assert "BAT1: 98% (Not charging)" in out
    assert "charge limit: n/a" in out
    assert "msi-ec:" in out
    assert "(unavailable)" in out


def test_doctor_json(
    monkeypatch, capsys, private_bus: str, reference_root: Path, daemon_factory
) -> None:
    daemon_factory(reference_root)
    code, out, err = _run(monkeypatch, capsys, private_bus, ["doctor", "--json"])
    assert code == 0
    assert err == ""
    payload = json.loads(out)
    codes = {finding["code"] for finding in payload["findings"]}
    assert "msi_ec_unsupported_firmware" in codes
    assert "ec_sys_write_support" in codes
    assert payload["summary"]["high"] >= 3
    assert "dump" not in payload


def test_doctor_text_and_dump(
    monkeypatch, capsys, private_bus: str, reference_root: Path, daemon_factory
) -> None:
    daemon_factory(reference_root)
    code, out, err = _run(monkeypatch, capsys, private_bus, ["doctor", "--dump"])
    assert code == 0
    assert err == ""
    assert "[HIGH] ec_sys_write_support" in out
    assert "Hardware dump:" in out
    assert "MS-1585" in out
    assert "TOPSECRET" not in out
    assert "17103BA94000" not in out


def test_doctor_json_dump(
    monkeypatch, capsys, private_bus: str, reference_root: Path, daemon_factory
) -> None:
    daemon_factory(reference_root)
    code, out, _ = _run(monkeypatch, capsys, private_bus, ["doctor", "--json", "--dump"])
    assert code == 0
    payload = json.loads(out)
    assert payload["dump"]["msi_ec"]["loaded"] is False
    assert payload["dump"]["ec_sys"]["write_support"] is True
    assert "TOPSECRET" not in out


def test_status_text_includes_msi_ec_attributes(
    monkeypatch, capsys, private_bus: str, healthy_root: Path, daemon_factory
) -> None:
    daemon_factory(healthy_root)
    code, out, err = _run(monkeypatch, capsys, private_bus, ["status"])
    assert code == 0
    assert err == ""
    assert "msi-ec:" in out
    assert "shift_mode: comfort" in out
    assert "available_shift_modes: eco, comfort, sport, turbo" in out
    assert "fw_version: 15A" in out
    assert "CPU: 35 % (msi_ec/cpu)" in out


def test_version_and_missing_command(monkeypatch, capsys) -> None:
    with pytest.raises(SystemExit) as exc_info:
        main(["--version"])
    assert exc_info.value.code == 0
    assert "msi-center 1.1.0" in capsys.readouterr().out

    with pytest.raises(SystemExit) as exc_info:
        main([])
    assert exc_info.value.code == 2


def test_main_reports_domain_errors(monkeypatch, capsys) -> None:
    import msi_center.clients.cli as cli_module
    from msi_center.core.errors import BackendError

    class _FailingClient:
        async def get_status(self) -> dict[str, object]:
            raise BackendError("daemon exploded")

        async def close(self) -> None:
            pass

    async def fake_connect(*args: object, **kwargs: object) -> _FailingClient:
        return _FailingClient()

    monkeypatch.setattr(cli_module.DaemonClient, "connect", fake_connect)
    code = main(["status"])
    captured = capsys.readouterr()
    assert code == 1
    assert captured.out == ""
    assert "error: daemon exploded" in captured.err


def test_no_daemon_reports_systemd_hint(
    monkeypatch, capsys, private_bus: str, tmp_path: Path
) -> None:
    code, out, err = _run(monkeypatch, capsys, private_bus, ["status"])
    assert code == 1
    assert out == ""
    assert "systemctl enable --now msi-centered" in err

    monkeypatch.setenv("MSI_CENTER_BUS_ADDRESS", f"unix:path={tmp_path / 'missing.sock'}")
    code = main(["doctor"])
    captured = capsys.readouterr()
    assert code == 1
    assert captured.out == ""
    assert "systemctl enable --now msi-centered" in captured.err
