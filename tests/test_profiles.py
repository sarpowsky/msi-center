from __future__ import annotations

from pathlib import Path

import pytest
from msi_test_helpers import add_dmi, write_text

from msi_center.backends.dmi import read_dmi
from msi_center.backends.host import HostSystem
from msi_center.core.errors import ProfileError
from msi_center.core.profiles import load_board_profile


def test_bundled_ms1585_profile_loads_by_board_name(reference_root: Path) -> None:
    identity = read_dmi(HostSystem(root=reference_root))
    profile = load_board_profile(identity)

    assert profile is not None
    assert profile.id == "MS-1585"
    assert "Katana 15 B12VGK" in profile.products
    assert profile.notes
    assert profile.kb_rgb is not None
    assert profile.kb_rgb.protocol == "msi_4zone_v1"
    assert profile.kb_rgb.vid == 0x1462
    assert profile.kb_rgb.pid == 0x1601
    assert profile.suggested_conflicts == ("mcontrolcenter", "isw", "openrgb")


def test_unknown_board_returns_none(tmp_path: Path) -> None:
    add_dmi(tmp_path, {"board_name": "MS-9999", "product_name": "Unknown Laptop"})
    identity = read_dmi(HostSystem(root=tmp_path))
    assert load_board_profile(identity) is None


def test_profile_can_match_by_product_name_when_board_is_unknown(tmp_path: Path) -> None:
    add_dmi(tmp_path, {"board_name": "Unknown", "product_name": "Katana 15 B12VFK"})
    identity = read_dmi(HostSystem(root=tmp_path))
    profile = load_board_profile(identity)
    assert profile is not None
    assert profile.id == "MS-1585"


def test_custom_profile_dir_and_malformed_profile_raises(tmp_path: Path) -> None:
    profiles_dir = tmp_path / "profiles"
    write_text(
        profiles_dir,
        "MS-0001.toml",
        '[board]\nid = "MS-0001"\nproducts = ["Test Book"]\nnotes = "n"\n'
        '[lighting.kb_rgb]\nprotocol = "x"\nvid = 1\npid = 2\n'
        "[quirks]\nsuggested_external_conflicts = []\n",
    )
    add_dmi(tmp_path, {"board_name": "MS-0001", "product_name": "Test Book"})
    identity = read_dmi(HostSystem(root=tmp_path))

    profile = load_board_profile(identity, profiles_dir=profiles_dir)
    assert profile is not None
    assert profile.id == "MS-0001"
    assert profile.kb_rgb is not None
    assert profile.kb_rgb.vid == 1
    assert profile.kb_rgb.pid == 2

    write_text(profiles_dir, "MS-0002.toml", "[board\nbroken")
    add_dmi(tmp_path, {"board_name": "MS-0002"})
    identity2 = read_dmi(HostSystem(root=tmp_path))
    with pytest.raises(ProfileError):
        load_board_profile(identity2, profiles_dir=profiles_dir)


def test_exact_board_match_beats_earlier_product_match(tmp_path: Path) -> None:
    profiles_dir = tmp_path / "profiles"
    write_text(
        profiles_dir,
        "A.toml",
        '[board]\nid = "MS-AAAA"\nproducts = ["Test Book"]\nnotes = "a"\n',
    )
    write_text(
        profiles_dir,
        "B.toml",
        '[board]\nid = "MS-BBBB"\nproducts = ["Other Book"]\nnotes = "b"\n',
    )
    add_dmi(tmp_path, {"board_name": "MS-BBBB", "product_name": "Test Book"})
    identity = read_dmi(HostSystem(root=tmp_path))
    profile = load_board_profile(identity, profiles_dir=profiles_dir)
    assert profile is not None
    assert profile.id == "MS-BBBB"


def test_profile_validates_products_type_and_vid_pid_bounds(tmp_path: Path) -> None:
    profiles_dir = tmp_path / "profiles"
    write_text(
        profiles_dir,
        "BAD1.toml",
        '[board]\nid = "MS-BAD1"\nproducts = "Katana"\n',
    )
    add_dmi(tmp_path, {"board_name": "MS-BAD1"})
    identity = read_dmi(HostSystem(root=tmp_path))
    with pytest.raises(ProfileError):
        load_board_profile(identity, profiles_dir=profiles_dir)

    write_text(
        profiles_dir,
        "BAD1.toml",
        '[board]\nid = "MS-BAD1"\nproducts = ["x"]\n'
        '[lighting.kb_rgb]\nprotocol = "x"\nvid = 70000\npid = 2\n',
    )
    with pytest.raises(ProfileError):
        load_board_profile(identity, profiles_dir=profiles_dir)
