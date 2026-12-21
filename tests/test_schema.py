from __future__ import annotations

import pytest

from msi_center.core.errors import ValidationError
from msi_center.core.modules import ApplyOptions
from msi_center.core.schema import SettingSpec, SettingsSchema


def _schema() -> SettingsSchema:
    return SettingsSchema(
        [
            SettingSpec(key="enabled", kind="bool", label="Enabled"),
            SettingSpec(
                key="mode",
                kind="enum",
                label="Mode",
                choices=("auto", "silent", "max"),
            ),
            SettingSpec(key="level", kind="int", label="Level", min_value=0, max_value=10),
            SettingSpec(key="percent", kind="range", label="Percent", min_value=1, max_value=100),
            SettingSpec(key="color", kind="color", label="Color"),
            SettingSpec(key="tags", kind="list", label="Tags"),
            SettingSpec(key="interval", kind="duration", label="Interval", unit="s"),
            SettingSpec(
                key="ec_curve",
                kind="list",
                label="EC curve",
                risk="experimental",
                persist="session_only",
            ),
        ]
    )


def test_schema_validates_and_normalizes_all_supported_kinds() -> None:
    schema = _schema()
    patch = {
        "enabled": True,
        "mode": "silent",
        "level": 5,
        "percent": 50,
        "color": (10, 20, 30),
        "tags": ("a", "b"),
        "interval": 1.5,
    }
    assert schema.validate(patch) == {
        "enabled": True,
        "mode": "silent",
        "level": 5,
        "percent": 50,
        "color": [10, 20, 30],
        "tags": ["a", "b"],
        "interval": 1.5,
    }
    assert schema.spec("mode") is not None
    assert schema.spec("mode").risk == "normal"
    assert schema.spec("ec_curve").risk == "experimental"
    assert schema.spec("ec_curve").persist == "session_only"


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("enabled", 1),
        ("mode", "turbo"),
        ("level", True),
        ("level", 11),
        ("level", -1),
        ("percent", 0),
        ("percent", 101),
        ("color", [1, 2]),
        ("color", [1, 2, 256]),
        ("color", [1, 2, True]),
        ("tags", "not-a-list"),
        ("tags", ["ok", {"bad": 1}]),
        ("tags", ["ok", None]),
        ("tags", ["x"] * 257),
        ("interval", -1),
        ("interval", True),
        ("interval", float("nan")),
        ("interval", float("inf")),
        ("interval", float("-inf")),
    ],
)
def test_schema_rejects_invalid_values(key: str, value: object) -> None:
    with pytest.raises(ValidationError):
        _schema().validate({key: value})


def test_schema_rejects_unknown_settings_and_non_object_patch() -> None:
    with pytest.raises(ValidationError, match="unknown setting"):
        _schema().validate({"nope": 1})
    with pytest.raises(ValidationError):
        _schema().validate(["not", "a", "dict"])  # type: ignore[arg-type]


def test_schema_to_dict_and_constructor_validation() -> None:
    payload = _schema().to_dict()
    assert set(payload) == {"settings"}
    by_key = {item["key"]: item for item in payload["settings"]}
    assert by_key["mode"]["kind"] == "enum"
    assert by_key["mode"]["choices"] == ["auto", "silent", "max"]
    assert by_key["level"]["min_value"] == 0
    assert by_key["interval"]["unit"] == "s"
    assert by_key["ec_curve"]["risk"] == "experimental"
    assert by_key["ec_curve"]["persist"] == "session_only"

    with pytest.raises(ValueError, match="duplicate"):
        SettingsSchema(
            [
                SettingSpec(key="a", kind="bool", label="a"),
                SettingSpec(key="a", kind="bool", label="a"),
            ]
        )
    with pytest.raises(ValueError, match="kind"):
        SettingSpec(key="a", kind="sql", label="a")
    with pytest.raises(ValueError):
        SettingSpec(key="a", kind="bool", label="a", risk="dangerous")
    with pytest.raises(ValueError):
        SettingSpec(key="a", kind="bool", label="a", persist="forever")


def test_schema_color_list_and_item_and_duration_bounds() -> None:
    schema = SettingsSchema(
        [
            SettingSpec(
                key="colors",
                kind="color_list",
                label="Colors",
                min_items=1,
                max_items=13,
            ),
            SettingSpec(
                key="speed",
                kind="duration",
                label="Speed",
                min_value=0.1,
                max_value=60.0,
            ),
            SettingSpec(key="tags", kind="list", label="Tags", min_items=1, max_items=2),
        ]
    )
    assert schema.validate(
        {"colors": [[1, 2, 3], [4, 5, 6]], "speed": 0.1, "tags": ["a"]}
    ) == {
        "colors": [[1, 2, 3], [4, 5, 6]],
        "speed": 0.1,
        "tags": ["a"],
    }
    assert schema.validate({"speed": 60.0}) == {"speed": 60.0}
    payload = {item["key"]: item for item in schema.to_dict()["settings"]}
    assert payload["colors"]["min_items"] == 1
    assert payload["colors"]["max_items"] == 13
    assert payload["speed"]["min_value"] == 0.1
    assert payload["speed"]["max_value"] == 60.0
    assert payload["tags"]["min_items"] == 1
    assert payload["tags"]["max_items"] == 2

    for bad in (
        {"colors": []},
        {"colors": [[0, 0, 0]] * 14},
        {"colors": [[1, 2]]},
        {"colors": [[1, 2, 300]]},
        {"speed": 0.05},
        {"speed": 60.1},
        {"tags": []},
        {"tags": ["a", "b", "c"]},
    ):
        with pytest.raises(ValidationError):
            schema.validate(bad)

    with pytest.raises(ValueError):
        SettingSpec(key="x", kind="color_list", label="x", min_items=2, max_items=1)


def test_apply_options_from_dict() -> None:
    assert ApplyOptions.from_dict(None) == ApplyOptions()
    assert ApplyOptions.from_dict({"save": True}) == ApplyOptions(save=True)
    with pytest.raises(ValidationError):
        ApplyOptions.from_dict({"save": "yes"})
    with pytest.raises(ValidationError):
        ApplyOptions.from_dict({"unknown": 1})
    with pytest.raises(ValidationError):
        ApplyOptions.from_dict([])  # type: ignore[arg-type]
