from __future__ import annotations

from pathlib import Path

import pytest
from msi_test_helpers import write_text

from msi_center.backends.dmi import read_dmi
from msi_center.backends.ec_sys import EC_IO_PATH, EcSysFanCurveBackend
from msi_center.backends.host import HostSystem
from msi_center.backends.leds import read_led_brightness, write_led_brightness
from msi_center.backends.msi_ec import MSI_EC_BASE, MsiEcBackend
from msi_center.core.config import DaemonConfig, load_config
from msi_center.core.errors import BackendError, ConfigError, ProfileError, ValidationError
from msi_center.core.models import FanCurveProfile
from msi_center.core.profiles import load_board_profile
from msi_center.core.schema import SettingSpec, SettingsSchema


def write_io_file(root: Path, image: bytes | bytearray) -> Path:
    path = root / EC_IO_PATH.lstrip("/")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(bytes(image))
    return path


def test_experimental_fan_curves_config_defaults_false_and_parses_true(tmp_path: Path) -> None:
    host = HostSystem(root=tmp_path)
    assert load_config(host).fan_curves_enabled is False

    write_text(
        tmp_path,
        "/etc/msi-center/config.toml",
        "[experimental]\nfan_curves = true\n",
    )
    config = load_config(host)
    assert config.fan_curves_enabled is True
    assert config == DaemonConfig(fan_curves_enabled=True)

    write_text(
        tmp_path,
        "/etc/msi-center/config.toml",
        "[experimental]\nfan_curves = yes\n",
    )
    with pytest.raises(ConfigError):
        load_config(host)
    write_text(
        tmp_path,
        "/etc/msi-center/config.toml",
        "[experimental]\nunknown = true\n",
    )
    with pytest.raises(ConfigError):
        load_config(host)


def _write_board(root: Path, fan_curve_section: str = "") -> Path:
    profiles_dir = root / "profiles"
    write_text(
        root,
        "profiles/MS-0001.toml",
        '[board]\nid = "MS-0001"\nproducts = ["Test Book"]\nnotes = "n"\n'
        + fan_curve_section,
    )
    write_text(root, "/sys/class/dmi/id/board_name", "MS-0001\n")
    write_text(root, "/sys/class/dmi/id/product_name", "Test Book\n")
    return profiles_dir


def test_board_profile_parses_verified_fan_curve_section(tmp_path: Path) -> None:
    profiles_dir = _write_board(
        tmp_path,
        '[fan_curve]\nverified = true\nmode_register = "0x2c"\n'
        'auto_value = "0x0d"\nmanual_value = "0x0c"\n'
        'curve_register = "0x30"\nmax_points = 5\ntemp_min = 40\ntemp_max = 90\n'
        'min_top_fan = 80\nbios_versions = ["E1585IMS.10A"]\n',
    )
    identity = read_dmi(HostSystem(root=tmp_path))
    profile = load_board_profile(identity, profiles_dir=profiles_dir)
    assert profile is not None
    assert profile.fan_curve == FanCurveProfile(
        mode_register=0x2C,
        auto_value=0x0D,
        manual_value=0x0C,
        curve_register=0x30,
        max_points=5,
        temp_min=40,
        temp_max=90,
        min_top_fan=80,
        bios_versions=("E1585IMS.10A",),
    )

    # Absent section stays None.
    profiles_dir2 = _write_board(tmp_path / "plain")
    identity2 = read_dmi(HostSystem(root=tmp_path / "plain"))
    plain = load_board_profile(identity2, profiles_dir=profiles_dir2)
    assert plain is not None and plain.fan_curve is None


@pytest.mark.parametrize(
    "section",
    [
        '[fan_curve]\nmode_register = 44\nauto_value = 13\nmanual_value = 12\n'
        "curve_register = 48\nmax_points = 5\n",  # missing verified
        '[fan_curve]\nverified = false\nmode_register = 44\nauto_value = 13\n'
        "manual_value = 12\ncurve_register = 48\nmax_points = 5\n",
        '[fan_curve]\nverified = true\nmode_register = 300\nauto_value = 13\n'
        "manual_value = 12\ncurve_register = 48\nmax_points = 5\n",
        '[fan_curve]\nverified = true\nmode_register = 44\nauto_value = 13\n'
        "manual_value = 13\ncurve_register = 48\nmax_points = 5\n",
        '[fan_curve]\nverified = true\nmode_register = 44\nauto_value = 13\n'
        "manual_value = 12\ncurve_register = 250\nmax_points = 5\n",
        '[fan_curve]\nverified = true\nmode_register = 44\nauto_value = 13\n'
        "manual_value = 12\ncurve_register = 48\nmax_points = 0\n",
        '[fan_curve]\nverified = true\nmode_register = 44\nauto_value = 13\n'
        "manual_value = 12\ncurve_register = 48\nmax_points = 1\n"
        'bios_versions = ["1"]\n',
        '[fan_curve]\nverified = true\nmode_register = 50\nauto_value = 13\n'
        "manual_value = 12\ncurve_register = 48\nmax_points = 5\n"
        'bios_versions = ["1"]\n',  # mode register overlaps curve bytes
        '[fan_curve]\nverified = true\nmode_register = 44\nauto_value = 13\n'
        "manual_value = 12\ncurve_register = 48\nmax_points = 5\n",  # missing versions
        '[fan_curve]\nverified = true\nmode_register = 44\nauto_value = 13\n'
        "manual_value = 12\ncurve_register = 48\nmax_points = 5\n"
        'bios_versions = ["1"]\nmin_top_fan = 101\n',
        '[fan_curve]\nverified = true\nmode_register = 44\nauto_value = 13\n'
        "manual_value = 12\ncurve_register = 48\nmax_points = 5\n"
        "temp_min = 90\ntemp_max = 40\n",
    ],
)
def test_board_profile_rejects_invalid_or_unverified_fan_curve(
    tmp_path: Path, section: str
) -> None:
    profiles_dir = _write_board(tmp_path, section)
    identity = read_dmi(HostSystem(root=tmp_path))
    with pytest.raises(ProfileError):
        load_board_profile(identity, profiles_dir=profiles_dir)


def test_ec_sys_fan_curve_backend_reads_writes_bounded_bytes(tmp_path: Path) -> None:
    image = bytearray(256)
    image[0x2C] = 0x0D
    io_path = write_io_file(tmp_path, image)
    host = HostSystem(root=tmp_path)
    backend = EcSysFanCurveBackend(host)
    assert EC_IO_PATH == "/sys/kernel/debug/ec/ec0/io"
    assert backend.read_byte(0x2C) == 0x0D
    assert backend.read_byte(0x2D) == 0

    backend.write_byte(0x2C, 0x0C)
    assert backend.read_byte(0x2C) == 0x0C
    backend.write_bytes(0x30, bytes([40, 30, 60, 70]))
    assert backend.read_bytes(0x30, 4) == bytes([40, 30, 60, 70])
    assert io_path.read_bytes()[0x30:0x34] == bytes([40, 30, 60, 70])

    for offset, value in ((256, 1), (-1, 1), (1, 256), (1, -1), (True, 1)):
        with pytest.raises(ValueError):
            backend.write_byte(offset, value)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        backend.write_bytes(0xFC, bytes([1, 2, 3, 4, 5]))
    with pytest.raises(ValueError):
        backend.read_byte(300)


def test_ec_sys_fan_curve_backend_does_not_create_missing_io_and_reports_write_error(
    tmp_path: Path,
) -> None:
    host = HostSystem(root=tmp_path)
    backend = EcSysFanCurveBackend(host)
    assert backend.read_byte(0) is None
    with pytest.raises(BackendError):
        backend.write_byte(0, 1)
    with pytest.raises(BackendError):
        backend.write_bytes(0, b"\x01")
    assert not (tmp_path / EC_IO_PATH.lstrip("/")).exists()


def test_msi_ec_backend_allowlists_system_control_attributes(healthy_root: Path) -> None:
    host = HostSystem(root=healthy_root)
    write_text(healthy_root, f"{MSI_EC_BASE}/webcam_block", "off\n")
    write_text(healthy_root, f"{MSI_EC_BASE}/win_key", "left\n")
    write_text(healthy_root, f"{MSI_EC_BASE}/usb_power_share", "off\n")
    backend = MsiEcBackend(host)
    backend.write_attribute("webcam", "off")
    assert backend.read_bool("webcam") is False
    backend.write_attribute("webcam_block", "on")
    assert backend.read_bool("webcam_block") is True
    backend.write_attribute("fn_key", "right")
    assert backend.read_attribute("fn_key") == "right"
    backend.write_attribute("win_key", "right")
    assert backend.read_attribute("win_key") == "right"
    backend.write_attribute("usb_power_share", "on")
    assert backend.read_bool("usb_power_share") is True
    with pytest.raises(ValueError):
        backend.write_attribute("fw_version", "x")


def test_leds_backend_reads_and_writes_keyboard_backlight(tmp_path: Path) -> None:
    base = "/sys/class/leds/msiacpi::kbd_backlight"
    write_text(tmp_path, f"{base}/brightness", "2\n")
    write_text(tmp_path, f"{base}/max_brightness", "3\n")
    host = HostSystem(root=tmp_path)
    assert read_led_brightness(host, "msiacpi::kbd_backlight") == 2
    write_led_brightness(host, "msiacpi::kbd_backlight", 3, 3)
    assert read_led_brightness(host, "msiacpi::kbd_backlight") == 3
    for bad in ("../x", "bad name", "", "a/b"):
        with pytest.raises(ValueError):
            write_led_brightness(host, bad, 1, 3)
    for value in (-1, 4, True):
        with pytest.raises(ValueError):
            write_led_brightness(host, "msiacpi::kbd_backlight", value, 3)  # type: ignore[arg-type]
    with pytest.raises(BackendError):
        write_led_brightness(host, "msiacpi::missing", 1, 3)
    assert not (tmp_path / "sys/class/leds/msiacpi::missing/brightness").exists()


def test_schema_validates_curve_points_bounds_and_monotonicity() -> None:
    schema = SettingsSchema(
        [
            SettingSpec(
                key="curve",
                kind="curve",
                label="Fan curve",
                min_items=2,
                max_items=5,
                min_value=30,
                max_value=100,
            )
        ]
    )
    assert schema.validate({"curve": [[40, 30], [60, 30], [80, 100]]}) == {
        "curve": [[40, 30], [60, 30], [80, 100]]
    }
    assert schema.validate({"curve": [(40, 30), (60, 70)]}) == {
        "curve": [[40, 30], [60, 70]]
    }

    for bad in (
        "40:30",
        [[40, 30]],
        [[40, 30]] * 6,
        [[29, 30], [60, 70]],
        [[40, 30], [101, 70]],
        [[40, 30], [40, 70]],
        [[60, 30], [40, 70]],
        [[40, 70], [60, 30]],
        [[40, 30], [60, 101]],
        [[40, 30], [60, -1]],
        [[40, 30], [60, True]],
        [[40, 30], [60]],
        [[40, 30], "60:70"],
        [40, 30],
        [[True, 30], [60, 70]],
    ):
        with pytest.raises(ValidationError):
            schema.validate({"curve": bad})

    spec = SettingSpec(key="plain", kind="int", label="Plain")
    assert spec.kind == "int"


def test_product_name_fallback_strips_unverified_fan_curve_offsets(tmp_path: Path) -> None:
    section = (
        '[fan_curve]\nverified = true\nmode_register = 44\nauto_value = 13\n'
        'manual_value = 12\ncurve_register = 48\nmax_points = 5\n'
        'bios_versions = ["E1585IMS.10A"]\n'
    )
    root = tmp_path / "fallback"
    profiles_dir = _write_board(root, section)
    write_text(root, "/sys/class/dmi/id/board_name", "MS-9999\n")
    write_text(root, "/sys/class/dmi/id/product_name", "Test Book\n")
    identity = read_dmi(HostSystem(root=root))
    matched = load_board_profile(identity, profiles_dir=profiles_dir)
    assert matched is not None
    assert matched.id == "MS-0001"
    assert matched.fan_curve is None

    write_text(root, "/sys/class/dmi/id/board_name", "MS-0001\n")
    identity2 = read_dmi(HostSystem(root=root))
    exact = load_board_profile(identity2, profiles_dir=profiles_dir)
    assert exact is not None and exact.fan_curve is not None


def test_all_bundled_board_profiles_parse() -> None:
    from msi_center.core.models import DmiIdentity
    from msi_center.core.profiles import DEFAULT_PROFILES_DIR

    files = sorted(DEFAULT_PROFILES_DIR.glob("*.toml"))
    assert files
    for path in files:
        import tomllib

        data = tomllib.loads(path.read_text(encoding="utf-8"))
        board = data["board"]
        identity = DmiIdentity(
            sys_vendor="Micro-Star International Co., Ltd.",
            product_name=str(board.get("products", [""])[0]),
            product_version=None,
            board_name=str(board["id"]),
            bios_version="E1585IMS.10A",
        )
        profile = load_board_profile(identity)
        assert profile is not None
        assert profile.id == board["id"]
