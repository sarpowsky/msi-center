from __future__ import annotations

from msi_gui_preview import STATES

from msi_center.clients.gui.labels import (
    battery_line,
    choice_help,
    choice_label,
    cpu_temperature,
    gpu_temperature,
    main_fans,
    reason_text,
    sensor_groups,
    setting_help,
    setting_label,
    value_text,
)

SYSTEM = STATES["system"]


def test_known_values_get_plain_names_and_unknown_values_stay_readable() -> None:
    assert choice_label("shift_mode", "eco") == "Eco"
    assert "power" in choice_help("shift_mode", "eco").lower()
    assert choice_label("shift_mode", "extreme_mode") == "Extreme mode"
    assert choice_help("shift_mode", "extreme_mode") == ""
    assert setting_label({"key": "shift_mode", "label": "Shift mode"}) == "Performance mode"
    unknown = {"key": "gizmo", "label": "Gizmo level", "description": "Sets the gizmo"}
    assert setting_label(unknown) == "Gizmo level"
    assert setting_help(unknown) == "Sets the gizmo"
    assert setting_label({"key": "other_thing"}) == "Other thing"


def test_reason_text_explains_known_reasons_and_never_hides_unknown_ones() -> None:
    headline, help_text = reason_text("experimental_disabled")
    assert "turned off" in headline
    assert "/etc/msi-center/config.toml" in help_text
    assert "restart" in help_text
    assert reason_text("brand_new_reason")[0] == "Brand new reason"
    assert reason_text(None)[0]


def test_main_readings_do_not_repeat_the_same_sensor() -> None:
    assert cpu_temperature(SYSTEM) == 62  # coretemp package, not the msi_ec copy
    assert gpu_temperature(SYSTEM) == 47
    ec_only = {"temperatures": [{"chip": "msi_ec", "label": "CPU", "value_c": 51}]}
    assert cpu_temperature(ec_only) == 51
    assert cpu_temperature({}) is None


def test_zero_gpu_temperature_is_no_reading() -> None:
    state = {"temperatures": [{"chip": "msi_ec", "label": "GPU", "value_c": 0}]}
    assert gpu_temperature(state) is None


def test_main_fans_skip_empty_channels_but_keep_a_stopped_fan() -> None:
    assert [(fan.name, fan.text) for fan in main_fans(SYSTEM)] == [
        ("CPU fan", "2700 RPM"),
        ("GPU fan", "2480 RPM"),
    ]
    wmi = [fan for fan in SYSTEM["fans"] if fan["chip"] == "msi_wmi_platform"]
    old_driver = [
        {"chip": "msi_ec", "label": "CPU", "value": 45, "unit": "%"},
        {"chip": "msi_ec", "label": "GPU", "value": 40, "unit": "%"},
    ]
    names = [(fan.name, fan.text) for fan in main_fans({"fans": wmi + old_driver})]
    assert names == [("Fan 1", "2712 RPM"), ("Fan 2", "2490 RPM")]
    stopped = {
        "fans": [
            {"chip": "msi_wmi_platform", "label": f"fan{i}", "value": 0, "unit": "RPM"}
            for i in range(1, 5)
        ]
    }
    assert [fan.text for fan in main_fans(stopped)] == ["0 RPM", "0 RPM"]
    percent = {"fans": [{"chip": "msi_ec", "label": "CPU", "value": 45, "unit": "%"}]}
    assert [(fan.name, fan.text) for fan in main_fans(percent)] == [("CPU fan", "45 %")]


def test_sensor_groups_keep_every_reading_with_unique_names_and_source() -> None:
    groups = sensor_groups(SYSTEM)
    total = sum(len(group.sensors) for group in groups)
    assert total == len(SYSTEM["temperatures"]) + len(SYSTEM["fans"])
    assert groups[0].title == "Processor"
    assert groups[0].sensors[0].name == "Package"
    for group in groups:
        names = [sensor.name for sensor in group.sensors]
        assert len(names) == len(set(names)), group.title
    memory = next(group for group in groups if group.title == "Memory")
    assert [sensor.name for sensor in memory.sensors] == ["Module 1", "Module 2"]
    assert "coretemp/Package id 0" in groups[0].sensors[0].source


def test_missing_values_are_words_not_none() -> None:
    assert value_text("webcam", None) == "Unknown"
    assert value_text("charge_limit", 80) == "80%"
    assert value_text("curve", [[40, 30], [60, 70]]) == "40:30, 60:70"
    assert battery_line({"status": None}) == "Status unknown"
    assert battery_line({"status": "Charging", "charge_limit": 80}) == "Charging, stops at 80%"
    assert battery_line({"status": "Full", "charge_limit": 100}) == "Full"
    groups = sensor_groups({"temperatures": [{"chip": "x", "label": "y", "value_c": None}]})
    assert groups[0].sensors[0].text == "No reading"
