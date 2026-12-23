from __future__ import annotations

import os
import threading
import time
from typing import Any

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from msi_gui_preview import SCHEMAS, STATES, FakeModule
from PyQt6.QtWidgets import QApplication

from msi_center.clients.gui.model import ModuleModel
from msi_center.core.errors import NotAuthorizedError
from msi_center.modules.lighting.ui import LightingPage

DEFAULT_PATCH = {
    "effect": "steady",
    "colors": [[255, 0, 0], [0, 255, 0], [0, 0, 255], [255, 255, 0]],
    "speed": 3.0,
    "direction": "left_to_right",
    "zone_mask": 15,
}


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    app = QApplication.instance() or QApplication([])
    assert isinstance(app, QApplication)
    return app


def _page(state: dict[str, Any] | None = None) -> tuple[LightingPage, FakeModule, ModuleModel]:
    fake = FakeModule(state or STATES["lighting"], plain=True)
    model = ModuleModel("Lighting", fake, fake.state)
    return LightingPage(model), fake, model


def test_unknown_state_is_shown_as_a_draft(qapp: QApplication) -> None:
    page, fake, _model = _page()
    assert "unknown" in page.state_label.text()
    assert "draft" in page.state_label.text()
    assert page.build_patch() == DEFAULT_PATCH
    assert fake.calls == []


def test_colors_paint_the_selected_zone_or_all(qapp: QApplication) -> None:
    page, _fake, _model = _page()
    page.swatches["Red"].click()
    assert page.preview.colors == [(255, 0, 0)] * 4
    assert page.swatches["Red"].current
    page.zone_choice.button_for(1).click()
    page.swatches["Blue"].click()
    assert page.preview.colors[1] == (0, 0, 255)
    assert page.preview.colors[0] == (255, 0, 0)
    page.preview.zone_clicked.emit(3)
    assert page.zone_choice.value() == 3
    page.rainbow_btn.click()
    assert page.preview.colors == [(255, 0, 0), (255, 165, 0), (0, 255, 0), (0, 0, 255)]
    assert page.zone_choice.value() is None and page.zone_choice.buttons[0].isChecked()


def test_effect_shows_only_the_options_it_uses(qapp: QApplication) -> None:
    page, _fake, _model = _page()
    expected = {
        "steady": (False, False),
        "breathing": (True, False),
        "color_cycle": (True, False),
        "wave": (True, True),
        "off": (False, False),
    }
    for effect, (speed, direction) in expected.items():
        page.effect_choice.button_for(effect).click()
        assert (not page.speed_row.isHidden(), not page.direction_row.isHidden()) == (
            speed,
            direction,
        )


def test_zones_left_alone_are_not_written(qapp: QApplication) -> None:
    page, fake, _model = _page()
    page.effect_choice.button_for("wave").click()
    page.preview.colors[:2] = [(16, 32, 48), (64, 80, 96)]
    for zone in (2, 3):
        page.zone_choice.button_for(zone).click()
        assert not page.keep_check.isHidden()
        page.keep_check.click()
    page.speed.slider.setValue(50)
    page.direction_choice.button_for("right_to_left").click()
    page.apply_btn.click()
    assert fake.calls == [
        (
            {
                "effect": "wave",
                "colors": [[16, 32, 48], [64, 80, 96]],
                "speed": 5.0,
                "direction": "right_to_left",
                "zone_mask": 0b0011,
            },
            False,
        )
    ]


def test_no_zone_included_is_refused(qapp: QApplication) -> None:
    page, fake, _model = _page()
    page.preview.included = [False] * 4
    page.apply_btn.click()
    assert fake.calls == []
    assert page.notice.kind == "error" and "at least one" in page.notice.text


def test_apply_is_temporary_and_save_is_explicit(qapp: QApplication) -> None:
    page, fake, _model = _page()
    page.apply_btn.click()
    assert fake.calls == [(DEFAULT_PATCH, False)]
    assert "Sent" in page.status_label.text()
    assert "Last sent: Steady" in page.state_label.text()
    assert "cannot confirm" in page.state_label.text()
    page.apply_btn.click()  # write-only: sending the same thing again must work
    page.save_btn.click()
    assert [save for _patch, save in fake.calls] == [False, False, True]


def test_off_can_be_saved(qapp: QApplication) -> None:
    page, fake, _model = _page()
    page.effect_choice.button_for("off").click()
    page.save_btn.click()
    patch, save = fake.calls[0]
    assert patch["effect"] == "off" and patch["zone_mask"] == 15 and save is True


def test_write_error_keeps_the_draft_and_the_unknown_state(qapp: QApplication) -> None:
    page, fake, _model = _page()
    page.swatches["Cyan"].click()
    fake.error = RuntimeError("hid write failed")
    page.apply_btn.click()
    assert "hid write failed" in page.notice.text
    assert "unknown" in page.state_label.text()
    assert page.preview.colors == [(0, 255, 255)] * 4
    assert page.apply_btn.isEnabled()


def test_denied_write_retries_with_the_same_save_flag(qapp: QApplication) -> None:
    page, fake, _model = _page()
    fake.error = NotAuthorizedError("polkit action denied")
    page.save_btn.click()
    fake.error = None
    retry = page.notice.action("Try again")
    assert retry is not None
    retry.click()
    assert fake.calls[0] == fake.calls[1] and fake.calls[1][1] is True


def test_known_state_loads_into_the_draft(qapp: QApplication) -> None:
    page, _fake, _model = _page(
        {
            "known": True,
            "unverified": True,
            "settings": {
                "effect": "breathing",
                "colors": [[10, 20, 30]],
                "speed": 5.0,
                "direction": "right_to_left",
                "zone_mask": 0b0101,
            },
        }
    )
    assert page.effect == "breathing"
    assert page.speed.value() == 50
    assert page.direction_choice.value() == "right_to_left"
    assert page.preview.included == [True, False, True, False]
    assert page.preview.colors == [(10, 20, 30)] * 4


def test_external_change_and_availability(qapp: QApplication) -> None:
    page, fake, _model = _page()
    fake.state_callbacks[0](
        {"known": True, "settings": {**DEFAULT_PATCH, "effect": "breathing"}}
    )
    assert page.effect == "breathing"
    page.swatches["Red"].click()
    # The same state again must not throw away the edit in progress.
    fake.state_callbacks[0](
        {"known": True, "settings": {**DEFAULT_PATCH, "effect": "breathing"}}
    )
    assert page.preview.colors == [(255, 0, 0)] * 4
    fake.availability_callbacks[0](False, "hid_controller_missing")
    assert not page.apply_btn.isEnabled() and not page.save_btn.isEnabled()
    assert "No supported RGB keyboard" in page.state_label.text()
    page._apply(save=False)
    assert fake.calls == []
    fake.availability_callbacks[0](True, None)
    assert page.apply_btn.isEnabled()


def test_busy_write_blocks_a_second_click(qapp: QApplication) -> None:
    page, fake, _model = _page()
    fake.deferred = []
    page.apply_btn.click()
    assert not page.apply_btn.isEnabled()
    page._apply(save=False)
    assert len(fake.calls) == 1
    state = {"known": True, "settings": DEFAULT_PATCH}
    worker = threading.Thread(target=fake.deferred[0].set_result, args=(state,))
    worker.start()
    worker.join(2)
    deadline = time.time() + 2
    while not page.apply_btn.isEnabled() and time.time() < deadline:
        qapp.processEvents()
    assert page.apply_btn.isEnabled()


def test_brightness_scales_rgb_colors_and_applies_on_its_own(qapp: QApplication) -> None:
    lighting = FakeModule(STATES["lighting"], plain=True)
    controls = FakeModule(STATES["system_controls"])
    page = LightingPage(
        ModuleModel("Lighting", lighting, lighting.state),
        ModuleModel(
            "System Controls", controls, controls.state, SCHEMAS["system_controls"]
        ),
    )
    assert page.brightness_row is not None
    page.brightness_row.control.button_for(1).click()  # type: ignore[attr-defined]
    assert controls.calls == []
    assert len(lighting.calls) == 1
    patch, save = lighting.calls[0]
    assert save is False
    assert patch["colors"] == [[85, 0, 0], [0, 85, 0], [0, 0, 85], [85, 85, 0]]
    assert patch["effect"] == "steady" and patch["zone_mask"] == 15
    # The draft keeps the full colours, so raising brightness restores them.
    assert page.preview.colors == [(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0)]
    page.brightness_row.control.button_for(3).click()  # type: ignore[attr-defined]
    assert lighting.calls[1][0]["colors"] == [
        [255, 0, 0],
        [0, 255, 0],
        [0, 0, 255],
        [255, 255, 0],
    ]
    assert page.preview.colors == [(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0)]


def test_brightness_off_sends_black_and_dims_the_preview(qapp: QApplication) -> None:
    lighting = FakeModule(STATES["lighting"], plain=True)
    page = LightingPage(ModuleModel("Lighting", lighting, lighting.state))
    page.brightness_row.control.button_for(0).click()  # type: ignore[attr-defined]
    assert lighting.calls[0][0]["colors"] == [[0, 0, 0]] * 4
    assert page.preview.brightness == 0
    assert page.brightness_row.control.value() == 0  # type: ignore[attr-defined]


def test_brightness_dims_animated_keyframes_and_keeps_the_draft_after_sync(
    qapp: QApplication,
) -> None:
    lighting = FakeModule(STATES["lighting"], plain=True)
    page = LightingPage(ModuleModel("Lighting", lighting, lighting.state))
    page.effect_choice.button_for("wave").click()
    page.brightness_row.control.button_for(2).click()  # type: ignore[attr-defined]
    patch = lighting.calls[0][0]
    assert patch["effect"] == "wave"
    assert patch["colors"] == [[170, 0, 0], [0, 170, 0], [0, 0, 170], [170, 170, 0]]
    # The daemon returns those scaled colours; the page keeps the editable draft.
    assert page.brightness_row.control.value() == 2  # type: ignore[attr-defined]
    assert page.preview.brightness == 2
    assert page.preview.colors == [(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0)]

    # A change from another client replaces the draft at full brightness.
    lighting.state_callbacks[0](
        {
            "known": True,
            "unverified": True,
            "settings": {**DEFAULT_PATCH, "colors": [[1, 2, 3]], "effect": "steady"},
        }
    )
    assert page.brightness_row.control.value() == 3  # type: ignore[attr-defined]
    assert page.preview.brightness == 3
    assert page.preview.colors == [(1, 2, 3)] * 4


def test_ec_brightness_is_used_only_when_lighting_is_unavailable(
    qapp: QApplication,
) -> None:
    lighting = FakeModule(STATES["lighting"], plain=True)
    lighting_model = ModuleModel("Lighting", lighting, lighting.state)
    lighting_model.set_available(False, "hid_controller_missing")
    controls = FakeModule(STATES["system_controls"])
    page = LightingPage(
        lighting_model,
        ModuleModel(
            "System Controls", controls, controls.state, SCHEMAS["system_controls"]
        ),
    )
    assert page.brightness_row is not None
    page.brightness_row.control.button_for(0).click()  # type: ignore[attr-defined]
    assert controls.calls == [({"keyboard_backlight": 0}, False)]
    assert lighting.calls == []
