"""Helpers for building fake sysfs/proc/etc trees used by tests."""

from __future__ import annotations

from pathlib import Path

KERNEL_RELEASE = "7.0.9-1-cachyos"
KATANA_UDEV_RULE = (
    'KERNEL=="hidraw*", ATTRS{idVendor}=="1462", ATTRS{idProduct}=="1601", '
    'MODE="0666", TAG+="uaccess"\n'
)
KATANA_HID_UEVENT = (
    "DRIVER=hid-generic\n"
    "HID_ID=0003:00001462:00001601\n"
    "HID_NAME=MSI MysticLight MS-1565\n"
    "HID_PHYS=usb-0000:00:14.0-7/input0\n"
    "HID_UNIQ=17103BA94000\n"
    "MODALIAS=hid:b0003g0001v00001462p00001601\n"
)
STEELSERIES_HID_UEVENT = (
    "DRIVER=hid-generic\n"
    "HID_ID=0003:00001038:00001122\n"
    "HID_NAME=SteelSeries APEX 5\n"
)


def write_text(root: Path, relative: str, content: str) -> Path:
    path = root / relative.lstrip("/")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def make_dir(root: Path, relative: str) -> Path:
    path = root / relative.lstrip("/")
    path.mkdir(parents=True, exist_ok=True)
    return path


def add_hwmon(
    root: Path,
    index: int,
    chip: str,
    files: dict[str, str] | None = None,
) -> Path:
    base = make_dir(root, f"/sys/class/hwmon/hwmon{index}")
    write_text(root, f"/sys/class/hwmon/hwmon{index}/name", f"{chip}\n")
    for name, value in (files or {}).items():
        write_text(root, f"/sys/class/hwmon/hwmon{index}/{name}", f"{value}\n")
    return base


def add_dmi(root: Path, overrides: dict[str, str] | None = None) -> None:
    values = {
        "sys_vendor": "Micro-Star International Co., Ltd.",
        "product_name": "Katana 15 B12VGK",
        "product_version": "REV:1.0",
        "board_name": "MS-1585",
        "bios_version": "E1585IMS.10A",
    }
    values.update(overrides or {})
    for key, value in values.items():
        write_text(root, f"/sys/class/dmi/id/{key}", f"{value}\n")


def add_hidraw(
    root: Path,
    name: str,
    uevent: str = KATANA_HID_UEVENT,
    node_mode: int | None = 0o666,
    create_node: bool = True,
) -> None:
    write_text(root, f"/sys/class/hidraw/{name}/device/uevent", uevent)
    if create_node:
        node = write_text(root, f"/dev/{name}", "")
        if node_mode is not None:
            node.chmod(node_mode)


def build_reference_root(root: Path) -> Path:
    """State observed on the development Katana: msi-ec installed but rejected."""
    root.mkdir(parents=True, exist_ok=True)
    add_dmi(root)
    write_text(root, "/sys/class/dmi/id/board_serial", "TOPSECRET_SERIAL\n")
    write_text(root, "/sys/class/dmi/id/product_uuid", "TOPSECRET_UUID\n")
    write_text(root, "/proc/sys/kernel/osrelease", f"{KERNEL_RELEASE}\n")

    write_text(root, "/etc/modules-load.d/msi-ec.conf", "msi-ec\n")
    write_text(root, "/etc/modules-load.d/msi.conf", "msi-ec\n")
    write_text(root, "/etc/modules-load.d/isw-ec_sys.conf", "ec_sys\n")
    write_text(
        root,
        "/etc/modprobe.d/isw-ec_sys.conf",
        "# managed by isw\noptions ec_sys write_support=1\n",
    )

    write_text(
        root,
        f"/lib/modules/{KERNEL_RELEASE}/updates/dkms/msi-ec.ko.zst",
        "",
    )
    write_text(root, "/proc/modules", "ec_sys 12288 0 - Live 0x0000000000000000\n")
    write_text(root, "/sys/module/ec_sys/parameters/write_support", "Y\n")

    add_hwmon(root, 0, "ADP1")
    add_hwmon(root, 2, "BAT1")
    add_hwmon(root, 4, "msi_wmi_platform", {"fan1_input": "3582", "fan2_input": "3582"})
    add_hwmon(
        root,
        7,
        "coretemp",
        {"temp1_input": "55000", "temp1_label": "Package id 0"},
    )

    write_text(root, "/sys/class/power_supply/BAT1/type", "Battery\n")
    write_text(root, "/sys/class/power_supply/BAT1/capacity", "98\n")
    write_text(root, "/sys/class/power_supply/BAT1/status", "Not charging\n")
    write_text(root, "/sys/class/power_supply/ADP1/type", "Mains\n")
    write_text(root, "/sys/class/power_supply/ADP1/online", "1\n")
    # Peripheral device battery (e.g. MagSafe cable) seen on real systems.
    write_text(
        root,
        "/sys/class/power_supply/apple_mfi_fastcharge_1-10/type",
        "Battery\n",
    )
    write_text(
        root,
        "/sys/class/power_supply/apple_mfi_fastcharge_1-10/scope",
        "Device\n",
    )
    write_text(root, "/sys/class/power_supply/apple_mfi_fastcharge_1-10/capacity", "0\n")
    write_text(root, "/sys/class/power_supply/apple_mfi_fastcharge_1-10/status", "Unknown\n")

    add_hidraw(root, "hidraw0", node_mode=0o666)
    write_text(root, "/etc/udev/rules.d/99-msi-katana-rgb.rules", KATANA_UDEV_RULE)
    make_dir(root, "/opt/msi-katana-rgb")
    write_text(root, "/usr/local/bin/msi-katana-rgb", "#!/bin/sh\n")
    write_text(root, "/usr/share/applications/msi-katana-rgb.desktop", "[Desktop Entry]\n")

    for tool in ("mcontrolcenter", "isw", "openrgb", "msi-perkeyrgb", "powerprofilesctl"):
        write_text(root, f"/usr/bin/{tool}", "")
    return root


def build_healthy_root(root: Path) -> Path:
    """A synthetic supported board with msi-ec working and no conflicts."""
    root.mkdir(parents=True, exist_ok=True)
    add_dmi(root)
    write_text(root, "/proc/sys/kernel/osrelease", f"{KERNEL_RELEASE}\n")

    write_text(root, "/etc/modules-load.d/msi-ec.conf", "msi-ec\n")
    write_text(
        root,
        f"/lib/modules/{KERNEL_RELEASE}/updates/dkms/msi-ec.ko.zst",
        "",
    )
    write_text(root, "/proc/modules", "msi_ec 20480 0 - Live 0x0000000000000000\n")
    write_text(root, "/sys/module/msi_ec/version", "0.12\n")
    base = "/sys/devices/platform/msi-ec"
    make_dir(root, base)
    attributes = {
        "available_shift_modes": "eco\ncomfort\nsport\nturbo",
        "shift_mode": "comfort",
        "available_fan_modes": "auto\nsilent\nbasic\nadvanced",
        "fan_mode": "auto",
        "cooler_boost": "off",
        "super_battery": "off",
        "webcam": "on",
        "fn_key": "left",
        "fw_version": "15A",
        "fw_release_date": "2024-01-01",
    }
    for key, value in attributes.items():
        write_text(root, f"{base}/{key}", f"{value}\n")
    write_text(root, f"{base}/cpu/realtime_temperature", "50\n")
    write_text(root, f"{base}/cpu/realtime_fan_speed", "35\n")
    write_text(root, f"{base}/gpu/realtime_temperature", "45\n")
    write_text(root, f"{base}/gpu/realtime_fan_speed", "30\n")

    add_hwmon(root, 4, "msi_wmi_platform", {"fan1_input": "3000", "fan2_input": "3100"})
    add_hwmon(
        root,
        7,
        "coretemp",
        {"temp1_input": "50000", "temp1_label": "Package id 0"},
    )
    write_text(root, "/sys/class/power_supply/BAT1/type", "Battery\n")
    write_text(root, "/sys/class/power_supply/BAT1/capacity", "75\n")
    write_text(root, "/sys/class/power_supply/BAT1/status", "Discharging\n")
    write_text(root, "/sys/class/power_supply/BAT1/charge_control_end_threshold", "80\n")
    write_text(root, "/sys/class/power_supply/BAT1/charge_control_start_threshold", "70\n")
    write_text(root, "/sys/class/power_supply/BAT1/energy_full", "50000000\n")
    write_text(root, "/sys/class/power_supply/BAT1/energy_full_design", "60000000\n")
    write_text(root, "/sys/class/power_supply/ADP1/type", "Mains\n")
    write_text(root, "/sys/class/power_supply/ADP1/online", "1\n")

    add_hidraw(root, "hidraw0", node_mode=0o600)
    return root
