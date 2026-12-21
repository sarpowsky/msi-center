from __future__ import annotations

import pytest

from msi_center.modules.lighting import protocol


def test_select_zones_packet_golden() -> None:
    packet = protocol.build_select_zones_packet(0b0101)
    assert len(packet) == 64
    assert packet == bytes([2, 1, 0b0101]) + bytes(61)


def test_save_and_load_flash_packets_golden() -> None:
    assert protocol.build_save_flash_packet() == bytes([2, 160]) + bytes(62)
    assert protocol.build_load_flash_packet() == bytes([2, 176]) + bytes(62)


def test_steady_effect_packet_golden() -> None:
    packet = protocol.build_set_effect_packet(
        "steady",
        [(255, 0, 0)],
        speed_seconds=3.0,
        direction="left_to_right",
    )
    expected = bytes([2, 2, 1, 0x2C, 0x01, 0, 0, 15, 1, 1, 100, 255, 0, 0]) + bytes(64 - 14)
    assert packet == expected


def test_breathing_two_keyframe_packet_golden() -> None:
    packet = protocol.build_set_effect_packet(
        "breathing",
        [(255, 0, 0), (0, 255, 0)],
        speed_seconds=4.5,
        direction="right_to_left",
    )
    expected = (
        bytes(
            [
                2,
                2,
                2,
                0xC2,
                0x01,
                0,
                0,
                15,
                1,
                0,
                0,
                255,
                0,
                0,
                100,
                0,
                255,
                0,
            ]
        )
        + bytes(64 - 18)
    )
    assert packet == expected


def test_color_cycle_single_color_uses_final_time_100_and_wave_directions() -> None:
    # The legacy protocol always marks the last keyframe with time=100, even for
    # a single color; preserve that exact packet behavior.
    cycle = protocol.build_set_effect_packet("color_cycle", [(1, 2, 3)], 2.0, "left_to_right")
    assert cycle[2] == 3
    assert cycle[3:5] == bytes([200, 0])
    assert cycle[9] == 1
    assert cycle[10:14] == bytes([100, 1, 2, 3])

    left = protocol.build_set_effect_packet("wave", [(1, 2, 3)], 2.0, "left_to_right")
    right = protocol.build_set_effect_packet("wave", [(1, 2, 3)], 2.0, "right_to_left")
    assert left[2] == 4 and left[9] == 1
    assert right[9] == 0


def test_thirteen_keyframes_fit_and_fourteen_are_rejected() -> None:
    colors = [(i, i, i) for i in range(13)]
    packet = protocol.build_set_effect_packet("wave", colors, 3.0, "left_to_right")
    assert len(packet) == 64
    expected_times = [int(i * 100 / 12) for i in range(12)] + [100]
    assert expected_times == [0, 8, 16, 25, 33, 41, 50, 58, 66, 75, 83, 91, 100]
    for index, time_value in enumerate(expected_times):
        start = 10 + index * 4
        assert packet[start] == time_value
        assert packet[start + 1 : start + 4] == bytes([index, index, index])
    assert packet[62:] == b"\x00\x00"

    with pytest.raises(ValueError, match="at most 13"):
        protocol.build_set_effect_packet("wave", colors + [(0, 0, 0)], 3.0)


@pytest.mark.parametrize("mask", [0, 16, -1, True, "5"])
def test_validate_zone_mask_rejects_invalid(mask: object) -> None:
    with pytest.raises(ValueError):
        protocol.build_select_zones_packet(mask)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("effect", "colors", "speed", "direction"),
    [
        ("turbo", [(1, 2, 3)], 3.0, "left_to_right"),
        ("steady", [], 3.0, "left_to_right"),
        ("steady", [(1, 2)], 3.0, "left_to_right"),
        ("steady", [(1, 2, 256)], 3.0, "left_to_right"),
        ("steady", [(1, 2, True)], 3.0, "left_to_right"),
        ("steady", [(1, 2, 3)], -1.0, "left_to_right"),
        ("steady", [(1, 2, 3)], float("nan"), "left_to_right"),
        ("steady", [(1, 2, 3)], float("inf"), "left_to_right"),
        ("steady", [(1, 2, 3)], 700.0, "left_to_right"),
        ("steady", [(1, 2, 3)], 3.0, "upwards"),
    ],
)
def test_set_effect_packet_rejects_invalid_inputs(
    effect: str, colors: list[tuple[int, int, int]], speed: float, direction: str
) -> None:
    with pytest.raises(ValueError):
        protocol.build_set_effect_packet(effect, colors, speed, direction)


def test_speed_conversion_preserves_old_protocol_behavior() -> None:
    assert protocol.build_set_effect_packet("steady", [(0, 0, 0)], 1.5)[3:5] == bytes(
        [150, 0]
    )
    assert protocol.build_set_effect_packet("steady", [(0, 0, 0)], 0.0)[3:5] == bytes(
        [0, 0]
    )
