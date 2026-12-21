from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from msi_test_helpers import (
    KERNEL_RELEASE,
    STEELSERIES_HID_UEVENT,
    add_dmi,
    add_hidraw,
    make_dir,
    write_text,
)

from msi_center.backends.host import HostSystem
from msi_center.backends.legacy import scan_legacy_udev_rules
from msi_center.core.doctor import build_doctor_report, doctor_dict, render_doctor_text
from msi_center.core.snapshot import collect_snapshot


def test_doctor_findings_on_reference_katana(reference_root: Path) -> None:
    snapshot = collect_snapshot(HostSystem(root=reference_root))
    report = build_doctor_report(snapshot)
    by_code = {finding.code: finding for finding in report.findings}

    assert by_code["board_profile_matched"].severity == "ok"
    assert by_code["board_profile_matched"].details["board"] == "MS-1585"

    unsupported = by_code["msi_ec_unsupported_firmware"]
    assert unsupported.severity == "high"
    assert unsupported.details["inferred"] == "true"
    assert "msi_ec_ready" not in by_code
    assert "msi_ec_not_loaded" not in by_code

    assert by_code["ec_sys_write_support"].severity == "high"
    assert by_code["ec_sys_write_support"].details["loaded"] == "true"
    assert by_code["ec_sys_write_support"].details["configured_by"] == (
        "/etc/modprobe.d/isw-ec_sys.conf"
    )

    assert by_code["hid_controller_found"].severity == "ok"
    assert by_code["hid_controller_found"].details["node"] == "/dev/hidraw0"
    assert by_code["hidraw_world_writable"].severity == "high"
    assert by_code["hidraw_world_writable"].details["node"] == "/dev/hidraw0"

    assert by_code["legacy_udev_rule"].severity == "high"
    assert by_code["legacy_udev_rule"].details["path"] == (
        "/etc/udev/rules.d/99-msi-katana-rgb.rules"
    )
    assert "sudo msi-center migrate-katana-rgb" in by_code["legacy_udev_rule"].message
    assert by_code["legacy_install"].severity == "low"
    assert "sudo msi-center migrate-katana-rgb" in by_code["legacy_install"].message

    competing = [
        finding
        for finding in report.findings
        if finding.code in ("competing_tool_installed", "competing_tool_running")
    ]
    assert {finding.details["tool"] for finding in competing} == {
        "mcontrolcenter",
        "isw",
        "openrgb",
    }
    assert all(finding.severity == "low" for finding in competing)
    assert all(finding.details.get("tool") != "msi-perkeyrgb" for finding in report.findings)
    assert by_code["power_manager_present"].details["tool"] == "power-profiles-daemon"


def test_doctor_reports_missing_battery_charge_threshold(reference_root: Path) -> None:
    snapshot = collect_snapshot(HostSystem(root=reference_root))
    report = build_doctor_report(snapshot)
    by_code = {finding.code: finding for finding in report.findings}
    finding = by_code["battery_charge_threshold_missing"]
    assert finding.severity == "medium"
    assert finding.details["batteries"] == "BAT1"
    assert "msi-ec" in finding.message


def test_doctor_healthy_root_has_no_high_or_medium_findings(healthy_root: Path) -> None:
    snapshot = collect_snapshot(HostSystem(root=healthy_root))
    report = build_doctor_report(snapshot)
    by_code = {finding.code: finding for finding in report.findings}
    summary = doctor_dict(report, snapshot)["summary"]

    assert summary["high"] == 0
    assert summary["medium"] == 0
    assert by_code["msi_ec_ready"].severity == "ok"
    assert by_code["msi_ec_ready"].details["module_file"] == (
        f"/lib/modules/{KERNEL_RELEASE}/updates/dkms/msi-ec.ko.zst"
    )
    assert by_code["msi_ec_ready"].details["source"] == "dkms"
    assert by_code["msi_ec_ready"].details["version"] == "0.12"
    assert by_code["msi_ec_ready"].details["available_shift_modes"] == (
        "eco,comfort,sport,turbo"
    )
    assert by_code["msi_ec_ready"].details["available_fan_modes"] == (
        "auto,silent,basic,advanced"
    )
    assert "battery_charge_threshold_missing" not in by_code
    assert by_code["ec_sys_inactive"].severity == "ok"
    assert by_code["hid_controller_found"].severity == "ok"
    assert "hidraw_world_writable" not in by_code
    assert "legacy_udev_rule" not in by_code
    assert "legacy_install" not in by_code
    assert not any(code.startswith("competing_tool") for code in by_code)
    assert not any(code == "msi_ec_unsupported_firmware" for code in by_code)


def test_msi_ec_not_installed_scenario(tmp_path: Path) -> None:
    add_dmi(tmp_path)
    write_text(tmp_path, "/proc/sys/kernel/osrelease", f"{KERNEL_RELEASE}\n")
    snapshot = collect_snapshot(HostSystem(root=tmp_path))
    by_code = {f.code: f for f in build_doctor_report(snapshot).findings}
    assert by_code["msi_ec_not_installed"].severity == "medium"


def test_msi_ec_installed_but_not_loaded_scenario(tmp_path: Path) -> None:
    add_dmi(tmp_path)
    write_text(tmp_path, "/proc/sys/kernel/osrelease", f"{KERNEL_RELEASE}\n")
    write_text(tmp_path, f"/lib/modules/{KERNEL_RELEASE}/updates/dkms/msi-ec.ko.zst", "")
    snapshot = collect_snapshot(HostSystem(root=tmp_path))
    by_code = {f.code: f for f in build_doctor_report(snapshot).findings}
    assert by_code["msi_ec_not_loaded"].severity == "medium"
    assert "msi_ec_unsupported_firmware" not in by_code


def test_msi_ec_loaded_without_device_scenario(tmp_path: Path) -> None:
    add_dmi(tmp_path)
    write_text(tmp_path, "/proc/sys/kernel/osrelease", f"{KERNEL_RELEASE}\n")
    write_text(tmp_path, "/proc/modules", "msi_ec 20480 0 - Live 0x0\n")
    make_dir(tmp_path, "/sys/module/msi_ec")
    snapshot = collect_snapshot(HostSystem(root=tmp_path))
    by_code = {f.code: f for f in build_doctor_report(snapshot).findings}
    assert by_code["msi_ec_no_device"].severity == "high"


def test_msi_ec_loaded_device_without_attributes_scenario(tmp_path: Path) -> None:
    add_dmi(tmp_path)
    write_text(tmp_path, "/proc/sys/kernel/osrelease", f"{KERNEL_RELEASE}\n")
    write_text(tmp_path, "/proc/modules", "msi_ec 20480 0 - Live 0x0\n")
    make_dir(tmp_path, "/sys/module/msi_ec")
    make_dir(tmp_path, "/sys/devices/platform/msi-ec")
    snapshot = collect_snapshot(HostSystem(root=tmp_path))
    by_code = {f.code: f for f in build_doctor_report(snapshot).findings}
    assert by_code["msi_ec_attributes_missing"].severity == "high"


def test_ec_sys_configured_only_and_running_competitor(
    tmp_path: Path, reference_root: Path
) -> None:
    add_dmi(tmp_path)
    write_text(tmp_path, "/proc/sys/kernel/osrelease", f"{KERNEL_RELEASE}\n")
    write_text(
        tmp_path,
        "/etc/modprobe.d/isw-ec_sys.conf",
        "options ec_sys write_support=1\n",
    )
    snapshot = collect_snapshot(HostSystem(root=tmp_path))
    by_code = {f.code: f for f in build_doctor_report(snapshot).findings}
    assert by_code["ec_sys_write_support_configured"].severity == "medium"
    assert "ec_sys_write_support" not in by_code

    write_text(reference_root, "/proc/555/comm", "mcontrolcenter\n")
    ref_snapshot = collect_snapshot(HostSystem(root=reference_root))
    running = [
        f
        for f in build_doctor_report(ref_snapshot).findings
        if f.code == "competing_tool_running"
    ]
    assert len(running) == 1
    assert running[0].severity == "high"
    assert running[0].details["tool"] == "mcontrolcenter"


def test_power_manager_overlap_and_unexpected_hid_missing(
    tmp_path: Path, reference_root: Path
) -> None:
    write_text(reference_root, "/usr/bin/tlp", "")
    snapshot = collect_snapshot(HostSystem(root=reference_root))
    by_code = {f.code: f for f in build_doctor_report(snapshot).findings}
    assert by_code["power_manager_overlap"].severity == "medium"

    add_dmi(tmp_path)
    write_text(tmp_path, "/proc/sys/kernel/osrelease", f"{KERNEL_RELEASE}\n")
    empty_snapshot = collect_snapshot(HostSystem(root=tmp_path))
    empty_codes = {f.code: f for f in build_doctor_report(empty_snapshot).findings}
    assert empty_codes["hid_controller_missing"].severity == "medium"


def test_legacy_udev_scanner_ignores_msi_named_rule_for_other_vendor(tmp_path: Path) -> None:
    write_text(
        tmp_path,
        "/etc/udev/rules.d/99-msi-rgb.rules",
        'KERNEL=="hidraw*", SUBSYSTEM=="hidraw", ATTRS{idVendor}=="1038", '
        'ATTRS{idProduct}=="1122", MODE="0666"\n',
    )
    assert scan_legacy_udev_rules(HostSystem(root=tmp_path)) == ()


def test_legacy_udev_scanner_handles_comments_and_product_only_1462(tmp_path: Path) -> None:
    write_text(
        tmp_path,
        "/etc/udev/rules.d/99-msi-katana-rgb.rules",
        '# KERNEL=="hidraw*", ATTRS{idVendor}=="1462", ATTRS{idProduct}=="1601", '
        'MODE="0666"\n',
    )
    rules = scan_legacy_udev_rules(HostSystem(root=tmp_path))
    assert len(rules) == 1
    assert rules[0].mode_0666 is False

    write_text(
        tmp_path,
        "/etc/udev/rules.d/99-msi-katana-rgb.rules",
        "# old comment mentioning 1462 and 0666\n"
        'KERNEL=="hidraw*", ATTRS{idVendor}=="1462", ATTRS{idProduct}=="1601", TAG+="uaccess"\n',
    )
    rules = scan_legacy_udev_rules(HostSystem(root=tmp_path))
    assert len(rules) == 1
    assert rules[0].mode_0666 is False

    write_text(
        tmp_path,
        "/etc/udev/rules.d/99-other.rules",
        'KERNEL=="hidraw*", ATTRS{idProduct}=="1462", MODE="0666"\n',
    )
    rules = scan_legacy_udev_rules(HostSystem(root=tmp_path))
    assert [rule.path for rule in rules] == ["/etc/udev/rules.d/99-msi-katana-rgb.rules"]

    write_text(
        tmp_path,
        "/etc/udev/rules.d/99-other.rules",
        'KERNEL=="hidraw*", ATTRS{idVendor}=="1462", ATTRS{idProduct}=="1601", '
        'MODE="0666"\n',
    )
    rules = scan_legacy_udev_rules(HostSystem(root=tmp_path))
    assert {rule.path: rule.mode_0666 for rule in rules} == {
        "/etc/udev/rules.d/99-msi-katana-rgb.rules": False,
        "/etc/udev/rules.d/99-other.rules": True,
    }


def test_doctor_ignores_world_writable_other_vendor_hidraw(healthy_root: Path) -> None:
    add_hidraw(healthy_root, "hidraw1", uevent=STEELSERIES_HID_UEVENT, node_mode=0o666)
    snapshot = collect_snapshot(HostSystem(root=healthy_root))
    report = build_doctor_report(snapshot)
    codes = {finding.code for finding in report.findings}
    assert "hidraw_world_writable" not in codes
    assert all(finding.details.get("tool") != "msi-perkeyrgb" for finding in report.findings)


def test_doctor_reports_all_matching_hid_interfaces(healthy_root: Path) -> None:
    add_hidraw(healthy_root, "hidraw2", node_mode=0o600)
    snapshot = collect_snapshot(HostSystem(root=healthy_root))
    report = build_doctor_report(snapshot)
    by_code = {finding.code: finding for finding in report.findings}
    assert by_code["hid_controller_found"].details["nodes"] == "/dev/hidraw0,/dev/hidraw2"


def test_doctor_uses_profile_conflicts_with_resource_labels(healthy_root: Path) -> None:
    write_text(healthy_root, "/usr/bin/mcontrolcenter", "")
    write_text(healthy_root, "/usr/bin/openrgb", "")
    snapshot = collect_snapshot(HostSystem(root=healthy_root))
    assert snapshot.board_profile is not None
    narrow_profile = replace(snapshot.board_profile, suggested_conflicts=("openrgb",))
    narrowed = replace(snapshot, board_profile=narrow_profile)
    report = build_doctor_report(narrowed)
    competing = [
        finding
        for finding in report.findings
        if finding.code in ("competing_tool_installed", "competing_tool_running")
    ]
    assert [finding.details["tool"] for finding in competing] == ["openrgb"]
    assert competing[0].details["resource"] == "hidraw"


def test_collect_snapshot_probes_custom_profile_conflict_tools(
    tmp_path: Path, monkeypatch
) -> None:
    import msi_center.core.snapshot as snapshot_module
    from msi_center.core.models import BoardProfile

    write_text(tmp_path, "/usr/bin/custom-tool", "")
    profile = BoardProfile(
        id="MS-TEST",
        products=(),
        notes="",
        suggested_conflicts=("custom-tool",),
    )
    monkeypatch.setattr(snapshot_module, "load_board_profile", lambda identity: profile)
    snapshot = collect_snapshot(HostSystem(root=tmp_path))
    by_name = {tool.name: tool for tool in snapshot.tools}
    assert "custom-tool" in by_name
    assert by_name["custom-tool"].installed is True
    report = build_doctor_report(snapshot)
    competing = [
        finding for finding in report.findings if finding.code == "competing_tool_installed"
    ]
    assert [finding.details["tool"] for finding in competing] == ["custom-tool"]
    assert competing[0].details["resource"] == "unknown"


def test_doctor_dict_and_text_include_dump_and_hide_secrets(reference_root: Path) -> None:
    snapshot = collect_snapshot(HostSystem(root=reference_root))
    report = build_doctor_report(snapshot)

    plain = doctor_dict(report, snapshot)
    assert "dump" not in plain
    assert set(plain["device"]) == {
        "sys_vendor",
        "product_name",
        "product_version",
        "board_name",
        "bios_version",
    }
    assert plain["board_profile"] == "MS-1585"
    assert plain["kernel_release"] == KERNEL_RELEASE
    assert plain["findings"][0]["code"] == "board_profile_matched"
    assert set(plain["summary"]) == {"high", "medium", "low", "info", "ok"}

    with_dump = doctor_dict(report, snapshot, include_dump=True)
    assert "dump" in with_dump
    serialized = json.dumps(with_dump)
    assert "TOPSECRET" not in serialized
    assert "17103BA94000" not in serialized

    text = render_doctor_text(report, snapshot)
    assert "MS-1585" in text
    assert KERNEL_RELEASE in text
    assert "[HIGH] ec_sys_write_support" in text
    assert "Summary:" in text
    dumped_text = render_doctor_text(report, snapshot, include_dump=True)
    assert "Hardware dump:" in dumped_text
    assert "MS-1585" in dumped_text
    assert "TOPSECRET" not in dumped_text
    assert "17103BA94000" not in dumped_text
