"""Pages for modules with settings.

``ModulePage`` builds itself from the daemon schema, so a module this GUI has never heard
of still gets working controls. The subclasses only add what a known module deserves.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from functools import partial
from typing import Any

from PyQt6.QtWidgets import QHBoxLayout, QWidget

from msi_center.clients.gui.controls import (
    BoundRow,
    Control,
    bind_feedback,
    key_sides_row,
    make_control,
    setting_row,
)
from msi_center.clients.gui.curve import CurveEditor
from msi_center.clients.gui.labels import (
    battery_line,
    percent_text,
    reason_sentence,
    setting_help,
    setting_label,
    value_text,
)
from msi_center.clients.gui.model import Feedback, ModuleModel, same_value
from msi_center.clients.gui.widgets import (
    BatteryGauge,
    Notice,
    Page,
    Panel,
    Segmented,
    SettingRow,
    button,
    divider,
    text_label,
)
from msi_center.core.errors import ValidationError

# Returns hand-made rows and every setting key they take care of.
RowBuilder = Callable[[ModuleModel], tuple[dict[str, BoundRow], set[str]]]


def is_staged(spec: Mapping[str, Any]) -> bool:
    """Risky or many-part settings wait for an explicit Apply."""
    return spec.get("risk") == "experimental" or spec.get("kind") == "curve"


def _clear(panel: Panel) -> None:
    while panel.body.count():
        item = panel.body.takeAt(0)
        widget = item.widget() if item is not None else None
        if widget is not None:
            widget.hide()
            widget.setParent(None)  # type: ignore[call-overload]
            widget.deleteLater()


class SettingsPanel(Panel):
    """The settings of a module that apply as soon as they change."""

    def __init__(
        self,
        model: ModuleModel,
        *,
        skip: Collection[str] = (),
        special: RowBuilder | None = None,
    ) -> None:
        super().__init__()
        self.model = model
        self.rows: dict[str, BoundRow] = {}
        self.readonly: dict[str, SettingRow] = {}
        self._skip = set(skip)
        self._special = special
        model.schema_changed.connect(self.rebuild)
        model.changed.connect(self._sync)
        self.rebuild()

    def rebuild(self) -> None:
        for row in self.rows.values():
            self.model.changed.disconnect(row.sync)
        _clear(self)
        self.rows, handled = self._special(self.model) if self._special else ({}, set())
        self.readonly = {}
        self._row_count = 0
        covered = self._skip | handled
        self.message = text_label(role="soft", wrap=True)
        self.body.addWidget(self.message)
        for spec in self.model.specs:
            key = str(spec.get("key"))
            if is_staged(spec):
                covered.add(key)
            if key in covered:
                continue
            covered.add(key)
            built = setting_row(self.model, spec)
            if built is not None:
                self.rows[key] = built
            else:
                self._add_readonly(key, spec)
        if self.model.specs:
            for key in self.model.settings:
                if key not in covered:
                    self._add_readonly(key, {"key": key})
        for item in (*self.rows.values(), *self.readonly.values()):
            self.add_row(item)
        self._sync()

    def _add_readonly(self, key: str, spec: Mapping[str, Any]) -> None:
        self.readonly[key] = SettingRow(setting_label(spec), setting_help(spec), text_label())

    def _sync(self) -> None:
        for key, row in self.readonly.items():
            label = row.control
            label.setText(value_text(key, self.model.value(key)))  # type: ignore[attr-defined]
        text = ""
        if not self.model.available:
            text = reason_sentence(self.model.reason)
        elif not self.rows and not self.readonly:
            text = "This module has no settings here."
        self.message.setText(text)
        self.message.setVisible(bool(text))


class StagedPanel(Panel):
    """Settings that are prepared first and written with Apply."""

    def __init__(
        self,
        model: ModuleModel,
        report: Callable[[str], None],
        heading: str,
        *,
        explain_unavailable: bool = False,
    ) -> None:
        super().__init__()
        self.model = model
        self.inputs: dict[str, QWidget] = {}
        self._heading = heading
        self._report = report
        self._explain = explain_unavailable
        self._controls: dict[str, Control] = {}
        self._draft: set[str] = set()
        self._sent = False
        model.schema_changed.connect(self.rebuild)
        model.changed.connect(self._sync)
        model.feedback.connect(self._on_feedback)
        self.rebuild()

    def rebuild(self) -> None:
        _clear(self)
        self.inputs, self._controls, self._draft = {}, {}, set()
        self._row_count = 0
        self.body.addWidget(text_label(self._heading, "heading"))
        self.message = text_label(role="soft", wrap=True)
        self.body.addWidget(self.message)
        self.risk_notice = Notice()
        self.body.addWidget(self.risk_notice)
        for spec in filter(is_staged, self.model.specs):
            key = str(spec.get("key"))
            control = make_control(spec)
            if control is None:
                continue
            self._controls[key] = control
            self.inputs[key] = control.widget
            control.on_edit(partial(self._edited, key))
            if isinstance(control.widget, CurveEditor):
                self.body.addWidget(text_label(setting_label(spec), "label"))
                self.body.addWidget(text_label(setting_help(spec), "soft", wrap=True))
                self.body.addWidget(control.widget)
            else:
                self.add_row(SettingRow(setting_label(spec), setting_help(spec), control.widget))
        footer = QWidget()
        actions = QHBoxLayout(footer)
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(8)
        actions.addStretch(1)
        self.discard_btn = button("Discard", "quiet")
        self.discard_btn.clicked.connect(self.discard)
        self.apply_btn = button("Apply", "primary")
        self.apply_btn.clicked.connect(self._apply)
        actions.addWidget(self.discard_btn)
        actions.addWidget(self.apply_btn)
        self.body.addWidget(footer)
        self._footer = footer
        self._sync()

    def build_patch(self) -> dict[str, Any]:
        values = {key: self._controls[key].get() for key in self._controls if key in self._draft}
        return {
            key: value
            for key, value in values.items()
            if not same_value(self.model.settings.get(key), value)
        }

    def discard(self) -> None:
        self._draft.clear()
        self._sync()

    def _edited(self, key: str) -> None:
        self._draft.add(key)
        self._sync()

    def _apply(self) -> None:
        patch = self.build_patch()
        if not patch or self.model.busy:
            return
        try:
            for key in patch:
                widget = self.inputs[key]
                if isinstance(widget, CurveEditor):
                    widget.check()
        except ValidationError as exc:
            self._report(str(exc))
            return
        self._sent = True
        self.model.submit(patch)

    def _on_feedback(self, feedback: Feedback) -> None:
        if self._sent and feedback.kind == "success":
            self._draft.clear()
        if feedback.kind != "denied":
            self._sent = False
        self._sync()

    def _risk_text(self) -> str:
        notice = self.model.state.get("risk_notice")
        if isinstance(notice, str) and notice:
            return notice
        if any(spec.get("risk") == "experimental" for spec in self.model.specs):
            return (
                "Experimental. These settings need administrator permission and can put "
                "the hardware at risk."
            )
        return ""

    def _sync(self) -> None:
        available = self.model.available
        self.setVisible(bool(self._controls) or (self._explain and not available))
        for key, control in self._controls.items():
            if key not in self._draft:
                control.show(self.model.value(key))
            control.widget.setEnabled(available)
        text = "" if available else reason_sentence(self.model.reason)
        self.message.setText(text)
        self.message.setVisible(bool(text))
        risk = self._risk_text() if self._controls else ""
        if risk and risk != self.risk_notice.text:
            self.risk_notice.show_message("warning", risk)
        elif not risk:
            self.risk_notice.clear()
        self._footer.setVisible(bool(self._controls))
        ready = available and not self.model.busy and bool(self.build_patch())
        self.apply_btn.setEnabled(ready)
        self.discard_btn.setVisible(bool(self._draft))


class ModulePage(Page):
    def __init__(
        self,
        title: str,
        model: ModuleModel,
        *,
        skip: Collection[str] = (),
        special: RowBuilder | None = None,
    ) -> None:
        super().__init__(title)
        self.model = model
        self.settings = SettingsPanel(model, skip=skip, special=special)
        self.staged = StagedPanel(model, self.report_error, "Experimental settings")
        self.advice = Notice()
        self.build()
        self.content.addStretch(1)
        bind_feedback(self, model)
        model.changed.connect(self.sync)
        model.schema_changed.connect(self.sync)
        self.sync()

    def build(self) -> None:
        self.content.addWidget(self.settings)
        self.content.addWidget(self.staged)
        self.content.addWidget(self.advice)

    def report_error(self, text: str) -> None:
        self.notice.show_message("error", text, [("Dismiss", self.notice.clear)])

    def sync(self) -> None:
        model = self.model
        only_staged = (
            model.available and not self.settings.rows and not self.settings.readonly
        ) and bool(self.staged.inputs)
        self.settings.setVisible(not only_staged)
        risk = model.state.get("risk_notice")
        text = "\n".join(item for item in model.warnings if item != risk)
        if not text:
            self.advice.clear()
        elif text != self.advice.text:
            self.advice.show_message("advice", text)


class PerformancePage(ModulePage):
    """Performance and fan modes, with the experimental fan curve underneath."""

    def __init__(self, model: ModuleModel, fan: ModuleModel | None = None) -> None:
        self._fan = fan
        self.fan_curve: StagedPanel
        super().__init__("Performance", model)

    def build(self) -> None:
        self.content.addWidget(self.settings)
        self.content.addWidget(self.staged)
        self.content.addWidget(self.advice)
        if self._fan is not None:
            self.fan_curve = StagedPanel(
                self._fan, self.report_error, "Custom fan curve", explain_unavailable=True
            )
            self.content.addWidget(self.fan_curve)
            bind_feedback(self, self._fan)


class BatteryPage(ModulePage):
    def __init__(self, model: ModuleModel) -> None:
        super().__init__("Battery", model)

    def build(self) -> None:
        charge = Panel()
        head = QHBoxLayout()
        self.level_label = text_label(role="reading")
        self.charge_label = text_label(role="soft")
        head.addWidget(self.level_label, 1)
        head.addWidget(self.charge_label)
        charge.body.addLayout(head)
        self.gauge = BatteryGauge(20)
        charge.body.addWidget(self.gauge)
        self.health_label = text_label(role="soft", wrap=True)
        charge.body.addWidget(self.health_label)
        self.charge_panel = charge
        self.content.addWidget(charge)

        self.presets = Segmented([(60, "60%"), (80, "80%"), (100, "100%")])
        self.presets.selected.connect(
            lambda value: self.model.request({"charge_limit": value})
        )
        self.presets_line = divider()
        self.presets_row = SettingRow(
            "Stop charging at",
            "60% is easiest on the battery. 100% gives the longest time unplugged.",
            self.presets,
        )
        charge.body.addWidget(self.presets_line)
        charge.body.addWidget(self.presets_row)
        super().build()

    def sync(self) -> None:
        super().sync()
        limit = self.model.value("charge_limit")
        raw = self.model.state.get("battery")
        items = [item for item in raw if isinstance(item, dict)] if isinstance(raw, list) else []
        has_limit = self.model.spec("charge_limit") is not None
        self.charge_panel.setVisible(bool(items) or has_limit)
        item = items[0] if items else {}
        capacity = item.get("capacity_percent")
        self.level_label.setText(percent_text(capacity))
        self.charge_label.setText(
            battery_line({"status": item.get("status"), "charge_limit": limit})
        )
        self.gauge.set_values(capacity, limit)
        facts = []
        start = self.model.state.get("charge_start")
        if isinstance(start, int) and not isinstance(start, bool) and start < 100:
            facts.append(f"Charging starts again below {start}%.")
        if item.get("health_percent") is not None:
            health = percent_text(item["health_percent"])
            facts.append(f"The battery holds {health} of its original capacity.")
        for other in items[1:]:
            facts.append(
                f"{other.get('name')}: {percent_text(other.get('capacity_percent'))}, "
                f"{battery_line(other)}."
            )
        self.health_label.setText(" ".join(facts))
        self.health_label.setVisible(bool(facts))
        self.presets_line.setVisible(has_limit)
        self.presets_row.setVisible(has_limit)
        self.presets.set_value(limit)
        self.presets.setEnabled(self.model.available)


class SystemControlsPage(ModulePage):
    def __init__(
        self, model: ModuleModel, title: str = "System Controls", *, skip: Collection[str] = ()
    ) -> None:
        super().__init__(title, model, skip=skip, special=self._paired_keys)

    @staticmethod
    def _paired_keys(model: ModuleModel) -> tuple[dict[str, BoundRow], set[str]]:
        if model.spec("fn_key") is None or model.spec("win_key") is None:
            return {}, set()
        return {"fn_key": key_sides_row(model)}, {"fn_key", "win_key"}
