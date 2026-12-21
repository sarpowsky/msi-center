from __future__ import annotations

from pathlib import Path

from msi_test_helpers import add_hidraw, add_hwmon, make_dir, write_text

from msi_center.backends.hidraw import enumerate_hidraw
from msi_center.backends.host import HostSystem
from msi_center.backends.hwmon import FanReading, TemperatureReading, read_hwmon
from msi_center.backends.leds import LedInfo, read_leds
from msi_center.backends.power_supply import BatteryInfo, read_batteries
from msi_center.backends.tools import ToolStatus, probe_tools


def test_read_hwmon_temperatures_and_fans(reference_root: Path) -> None:
    readings = read_hwmon(HostSystem(root=reference_root))

    assert readings.temperatures == (
        TemperatureReading(
            chip="coretemp",
            label="Package id 0",
            value_c=55,
            source="hwmon7/temp1",
        ),
    )
    assert readings.fans == (
        FanReading(
            chip="msi_wmi_platform",
            label="fan1",
            value=3582,
            unit="RPM",
            source="hwmon4/fan1",
        ),
        FanReading(
            chip="msi_wmi_platform",
            label="fan2",
            value=3582,
            unit="RPM",
            source="hwmon4/fan2",
        ),
    )


def test_read_hwmon_default_labels_and_numeric_order(tmp_path: Path) -> None:
    add_hwmon(tmp_path, 10, "second", {"temp10_input": "30000", "temp2_input": "42000"})
    add_hwmon(tmp_path, 2, "first", {"fan2_input": "1200", "fan10_input": "1500"})
    readings = read_hwmon(HostSystem(root=tmp_path))

    assert [t.source for t in readings.temperatures] == ["hwmon10/temp2", "hwmon10/temp10"]
    assert [t.label for t in readings.temperatures] == ["temp2", "temp10"]
    assert [f.source for f in readings.fans] == ["hwmon2/fan2", "hwmon2/fan10"]
    assert [f.label for f in readings.fans] == ["fan2", "fan10"]


def test_read_batteries_skips_device_scope_peripheral(tmp_path: Path) -> None:
    write_text(
        tmp_path,
        "/sys/class/power_supply/apple_mfi_fastcharge_1-10/type",
        "Battery\n",
    )
    write_text(tmp_path, "/sys/class/power_supply/apple_mfi_fastcharge_1-10/scope", "Device\n")
    write_text(tmp_path, "/sys/class/power_supply/apple_mfi_fastcharge_1-10/capacity", "0\n")
    assert read_batteries(HostSystem(root=tmp_path)) == ()


def test_read_batteries(tmp_path: Path, reference_root: Path, healthy_root: Path) -> None:
    empty = read_batteries(HostSystem(root=tmp_path))
    assert empty == ()

    ref = read_batteries(HostSystem(root=reference_root))
    assert ref == (
        BatteryInfo(
            name="BAT1",
            capacity_percent=98,
            status="Not charging",
            charge_limit=None,
            charge_start=None,
        ),
    )

    healthy = read_batteries(HostSystem(root=healthy_root))
    assert healthy[0].charge_limit == 80
    assert healthy[0].charge_start == 70


def test_enumerate_hidraw_parses_uevent_and_node_mode(reference_root: Path) -> None:
    devices = enumerate_hidraw(HostSystem(root=reference_root))

    assert len(devices) == 1
    device = devices[0]
    assert device.name == "hidraw0"
    assert device.node == "/dev/hidraw0"
    assert device.vid == 0x1462
    assert device.pid == 0x1601
    assert device.product_name == "MSI MysticLight MS-1565"
    assert device.node_exists is True
    assert device.mode == 0o666
    assert device.world_writable is True


def test_enumerate_hidraw_handles_missing_node_and_uevent(tmp_path: Path) -> None:
    add_hidraw(tmp_path, "hidraw3", node_mode=0o600, create_node=False)
    make_dir(tmp_path, "/sys/class/hidraw/hidraw4/device")
    devices = enumerate_hidraw(HostSystem(root=tmp_path))

    assert len(devices) == 1
    assert devices[0].name == "hidraw3"
    assert devices[0].node_exists is False
    assert devices[0].mode is None
    assert devices[0].world_writable is False


def test_read_leds(tmp_path: Path, reference_root: Path) -> None:
    assert read_leds(HostSystem(root=reference_root)) == ()
    base = "/sys/class/leds/msiacpi::kbd_backlight"
    write_text(tmp_path, f"{base}/brightness", "2\n")
    write_text(tmp_path, f"{base}/max_brightness", "3\n")
    leds = read_leds(HostSystem(root=tmp_path))
    assert leds == (LedInfo(name="msiacpi::kbd_backlight", brightness=2, max_brightness=3),)


def test_probe_tools_installed_and_running(reference_root: Path) -> None:
    host = HostSystem(root=reference_root)
    names = ["mcontrolcenter", "isw", "power-profiles-daemon"]
    tools = {t.name: t for t in probe_tools(host, names)}

    assert tools["mcontrolcenter"] == ToolStatus(
        name="mcontrolcenter", installed=True, running=False, binary="/usr/bin/mcontrolcenter"
    )
    assert tools["isw"].installed is True
    assert tools["power-profiles-daemon"].installed is True
    assert tools["power-profiles-daemon"].binary == "/usr/bin/powerprofilesctl"

    write_text(reference_root, "/proc/555/comm", "mcontrolcenter\n")
    running = {t.name: t for t in probe_tools(host, ["mcontrolcenter"])}
    assert running["mcontrolcenter"].running is True

    missing = {t.name: t for t in probe_tools(host, ["tlp"])}
    assert missing["tlp"] == ToolStatus(name="tlp", installed=False, running=False, binary=None)

    # tlp-stat is a query tool, not the TLP service itself; /usr/lib daemons are found too.
    write_text(reference_root, "/proc/556/comm", "tlp-stat\n")
    write_text(reference_root, "/usr/lib/fake-daemon", "")
    statuses = {t.name: t for t in probe_tools(host, ["tlp", "fake-daemon"])}
    assert statuses["tlp"].running is False
    assert statuses["fake-daemon"].installed is True
    assert statuses["fake-daemon"].binary == "/usr/lib/fake-daemon"
