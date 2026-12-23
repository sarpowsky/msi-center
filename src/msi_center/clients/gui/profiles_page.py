"""PyQt6 Profiles & Automation page."""

from __future__ import annotations

import copy
import re
import threading
from collections.abc import Callable, Mapping
from concurrent.futures import Future
from pathlib import Path
from typing import Any

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QResizeEvent
from PyQt6.QtWidgets import (
    QBoxLayout,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLineEdit,
    QListWidget,
    QVBoxLayout,
    QWidget,
)

from msi_center.clients.gui.labels import profile_lines
from msi_center.clients.gui.widgets import (
    Choice,
    Disclosure,
    Page,
    Panel,
    SettingRow,
    button,
    text_label,
)

MAX_IMPORT_BYTES = 64 * 1024
_NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")
_RESTORE_STATES = {
    "idle": "Nothing has been restored since the service started.",
    "applied": "The last restore worked.",
    "completed": "The last restore worked.",
    "degraded": "The last restore is not complete.",
}


def suggest_name(text: str) -> str:
    """Turn what the user typed into a name the daemon accepts, or an empty string."""
    name = re.sub(r"[^a-z0-9_-]+", "-", text.strip().lower()).strip("-_")[:32]
    return name if _NAME.fullmatch(name) else ""


class ProfilesPage(Page):
    refresh_finished = pyqtSignal(object)  # type: ignore[call-arg]
    refresh_failed = pyqtSignal(str)  # type: ignore[call-arg]
    operation_finished = pyqtSignal(str, object)  # type: ignore[call-arg]
    operation_failed = pyqtSignal(str)  # type: ignore[call-arg]
    external_refresh = pyqtSignal()  # type: ignore[call-arg]

    def __init__(
        self,
        controller: Any,
        current_settings: Callable[[], Mapping[str, Any]] | None = None,
    ) -> None:
        super().__init__("Profiles & Automation")
        self._controller = controller
        self._current_settings = current_settings
        self._profiles: list[dict[str, Any]] = []
        self._auto: dict[str, Any] = {}
        self._boot: dict[str, Any] = {}
        self._restore: dict[str, Any] = {}
        self._loaded = False
        self._busy = False
        self._refresh_pending = False
        self._alive = True

        self.destroyed.connect(self._on_destroyed)
        self.refresh_finished.connect(self._on_refresh_finished)
        self.refresh_failed.connect(self._on_refresh_failed)
        self.operation_finished.connect(self._on_operation_finished)
        self.operation_failed.connect(self._on_operation_failed)
        self.external_refresh.connect(self._on_external_refresh)

        subscribe = getattr(controller, "subscribe_refresh", None)
        if callable(subscribe):
            subscribe(self._notify_refresh)

        self.content.addWidget(self._build_profiles())
        self.content.addWidget(self._build_automation())
        self.content.addWidget(self._build_restore())
        self.content.addStretch(1)
        self._update_buttons()
        self.refresh()

    # -- layout ----------------------------------------------------------------

    def _build_profiles(self) -> Panel:
        panel = Panel()
        head = QHBoxLayout()
        head.addWidget(text_label("Profiles", "heading"), 1)
        self.save_current_btn = button("Save current settings…")
        self.save_current_btn.clicked.connect(self._save_current_clicked)
        self.save_current_btn.setVisible(self._current_settings is not None)
        self.import_btn = button("Import…", "quiet")
        self.import_btn.clicked.connect(self._import_clicked)
        self.refresh_btn = button("Refresh", "quiet")
        self.refresh_btn.clicked.connect(self.refresh)
        head.addWidget(self.save_current_btn)
        panel.body.addLayout(head)

        self._split = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self._split.setSpacing(24)
        self.profile_list = QListWidget()
        self.profile_list.setObjectName("rows")
        self.profile_list.setAccessibleName("Profiles")
        self.profile_list.setMinimumWidth(190)
        self.profile_list.currentRowChanged.connect(self._update_selection)
        left = QVBoxLayout()
        left.addWidget(self.profile_list)
        tools = QHBoxLayout()
        tools.addWidget(self.import_btn)
        tools.addWidget(self.refresh_btn)
        tools.addStretch(1)
        left.addLayout(tools)
        left.addStretch(1)
        self._split.addLayout(left, 2)
        detail = QWidget()
        side = QVBoxLayout(detail)
        side.setContentsMargins(0, 4, 0, 0)
        side.setSpacing(8)
        self.profile_name_label = text_label(role="heading")
        self.profile_detail_label = text_label(role="soft", wrap=True)
        side.addWidget(self.profile_name_label)
        side.addWidget(self.profile_detail_label)
        side.addStretch(1)
        actions = QHBoxLayout()
        actions.setSpacing(6)
        self.apply_btn = button("Apply profile", "primary")
        self.apply_btn.clicked.connect(self._apply_selected)
        self.export_btn = button("Export…")
        self.export_btn.clicked.connect(self._export_clicked)
        self.delete_btn = button("Delete", "quiet")
        self.delete_btn.clicked.connect(self._delete_selected)
        for item in (self.apply_btn, self.export_btn, self.delete_btn):
            actions.addWidget(item)
        actions.addStretch(1)
        side.addLayout(actions)
        self._split.addWidget(detail, 3)
        panel.body.addLayout(self._split)
        return panel

    def _build_automation(self) -> Panel:
        panel = Panel("Switch automatically")
        self.ac_combo = self._add_combo(panel, "Plugged in")
        self.battery_combo = self._add_combo(panel, "On battery")
        self.ppd_toggle = Disclosure("Follow the desktop power mode")
        self.ppd_box = QWidget()
        ppd = Panel()
        ppd.setObjectName("group")
        ppd.body.setContentsMargins(0, 0, 0, 0)
        box = QVBoxLayout(self.ppd_box)
        box.setContentsMargins(0, 0, 0, 0)
        box.addWidget(
            text_label(
                "These rules follow power-profiles-daemon and win over the two above.",
                "soft",
                wrap=True,
            )
        )
        self.ppd_power_saver_combo = self._add_combo(ppd, "Power saver")
        self.ppd_balanced_combo = self._add_combo(ppd, "Balanced")
        self.ppd_performance_combo = self._add_combo(ppd, "Performance")
        box.addWidget(ppd)
        self.ppd_box.setVisible(False)
        self.ppd_toggle.toggled.connect(self.ppd_box.setVisible)
        panel.body.addWidget(self.ppd_toggle, 0, Qt.AlignmentFlag.AlignLeft)
        panel.body.addWidget(self.ppd_box)
        self.save_auto_btn = button("Save rules", "primary")
        self.save_auto_btn.clicked.connect(self._save_automation)
        panel.body.addWidget(self.save_auto_btn, 0, Qt.AlignmentFlag.AlignRight)
        return panel

    def _build_restore(self) -> Panel:
        panel = Panel("After startup and sleep")
        self.restore_profile_combo = self._add_combo(
            panel,
            "Restore profile",
            "At startup it wins over your last settings. After sleep your last settings win.",
            "Last settings only",
        )
        footer = QHBoxLayout()
        footer.setSpacing(6)
        self.restore_status_label = text_label(role="soft", wrap=True)
        self.clear_boot_btn = button("Use system default", "quiet")
        self.clear_boot_btn.setToolTip(
            "Forget this choice and use the profile set in /etc/msi-center/config.toml, if any"
        )
        self.clear_boot_btn.clicked.connect(self._clear_boot_restore)
        self.save_boot_btn = button("Save", "primary")
        self.save_boot_btn.clicked.connect(self._save_boot_restore)
        footer.addWidget(self.restore_status_label, 1)
        footer.addWidget(self.clear_boot_btn)
        footer.addWidget(self.save_boot_btn)
        panel.body.addLayout(footer)
        return panel

    def _add_combo(
        self, panel: Panel, label: str, help_text: str = "", none_text: str = "Do nothing"
    ) -> QComboBox:
        combo = Choice()
        combo.setFixedWidth(220)
        combo.setProperty("noneText", none_text)
        combo.addItem(none_text, None)
        combo.currentIndexChanged.connect(lambda _index: self._update_buttons())
        panel.add_row(SettingRow(label, help_text, combo))
        return combo

    def resizeEvent(self, event: QResizeEvent | None) -> None:
        super().resizeEvent(event)
        self._split.setDirection(
            QBoxLayout.Direction.TopToBottom
            if self.width() < 600
            else QBoxLayout.Direction.LeftToRight
        )

    # -- plumbing --------------------------------------------------------------

    def _on_destroyed(self, *args: object) -> None:
        self._alive = False

    def _safe_emit(self, signal: Any, *args: Any) -> None:
        if not self._alive:
            return
        try:
            signal.emit(*args)
        except (RuntimeError, AttributeError):
            pass

    def _notify_refresh(self) -> None:
        self._safe_emit(self.external_refresh)

    def _on_external_refresh(self) -> None:
        if self._busy:
            self._refresh_pending = True
        else:
            self.refresh()

    def _report_error(self, message: str) -> None:
        self.set_status("")
        self.notice.show_message("error", message, [("Dismiss", self.notice.clear)])

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._update_buttons()

    def _update_buttons(self) -> None:
        ready = self._loaded and not self._busy
        profile = self._selected()
        self.apply_btn.setEnabled(ready and profile is not None)
        self.export_btn.setEnabled(ready and profile is not None)
        self.delete_btn.setEnabled(ready and profile is not None)
        self.delete_btn.setVisible(profile is not None and not profile.get("builtin"))
        self.import_btn.setEnabled(ready)
        self.save_current_btn.setEnabled(ready)
        self.refresh_btn.setEnabled(not self._busy)
        self.save_auto_btn.setEnabled(ready and self._rules() != self._auto)
        self.save_boot_btn.setEnabled(ready and self._boot_choice() != self._boot.get("profile"))
        self.clear_boot_btn.setEnabled(ready)

    # -- reading the page ------------------------------------------------------

    def _selected(self) -> dict[str, Any] | None:
        item = self.profile_list.currentItem()
        name = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        return next((p for p in self._profiles if p.get("name") == name), None)

    def _boot_choice(self) -> str | None:
        choice = self.restore_profile_combo.currentData()
        return str(choice) if choice else None

    def _ppd_combos(self) -> tuple[tuple[str, QComboBox], ...]:
        return (
            ("power-saver", self.ppd_power_saver_combo),
            ("balanced", self.ppd_balanced_combo),
            ("performance", self.ppd_performance_combo),
        )

    def _rules(self) -> dict[str, Any]:
        rules: dict[str, Any] = {}
        for key, combo in (("on_ac", self.ac_combo), ("on_battery", self.battery_combo)):
            if combo.currentData():
                rules[key] = combo.currentData()
        ppd = {key: combo.currentData() for key, combo in self._ppd_combos()}
        ppd = {key: value for key, value in ppd.items() if value}
        if ppd:
            rules["on_ppd_profile"] = ppd
        return rules

    # -- filling the page ------------------------------------------------------

    def _fill_combo(self, combo: QComboBox, current: Any) -> None:
        combo.blockSignals(True)
        combo.clear()
        combo.addItem(str(combo.property("noneText")), None)
        names = [str(item["name"]) for item in self._profiles if item.get("name")]
        for name in names:
            combo.addItem(name, name)
        if current and current not in names:
            combo.addItem(f"{current} (missing)", current)
        combo.setCurrentIndex(max(0, combo.findData(current)) if current else 0)
        combo.blockSignals(False)

    def _fill_rules(self, rules: Mapping[str, Any]) -> None:
        self._fill_combo(self.ac_combo, rules.get("on_ac"))
        self._fill_combo(self.battery_combo, rules.get("on_battery"))
        ppd = rules.get("on_ppd_profile")
        ppd = ppd if isinstance(ppd, dict) else {}
        for key, combo in self._ppd_combos():
            self._fill_combo(combo, ppd.get(key))
        if ppd:
            self.ppd_toggle.setChecked(True)

    def _fill_list(self) -> None:
        selected = self._selected()
        wanted = selected.get("name") if selected else None
        self.profile_list.blockSignals(True)
        self.profile_list.clear()
        target = 0
        for row, profile in enumerate(self._profiles):
            name = str(profile.get("name"))
            active = bool(profile.get("active"))
            self.profile_list.addItem(f"{name} (active)" if active else name)
            item = self.profile_list.item(row)
            if item is not None:
                item.setData(Qt.ItemDataRole.UserRole, name)
            if name == wanted or (wanted is None and active):
                target = row
        if self._profiles:
            self.profile_list.setCurrentRow(target)
        self.profile_list.setFixedHeight(40 * max(3, min(6, len(self._profiles))) + 4)
        self.profile_list.blockSignals(False)
        self._update_selection()

    def _update_selection(self, *_args: object) -> None:
        profile = self._selected()
        if profile is None:
            self.profile_name_label.setText("")
            self.profile_detail_label.setText(
                "Select a profile to see what it changes." if self._loaded else "Loading…"
            )
        else:
            self.profile_name_label.setText(str(profile.get("name")))
            lines = [f"{title}\n{text}" for title, text in profile_lines(profile.get("modules"))]
            if not lines:
                lines = ["This profile has no settings yet, so applying it changes nothing."]
            if profile.get("builtin"):
                lines.append("Built in. It cannot be deleted.")
            self.profile_detail_label.setText("\n\n".join(lines))
        self._update_buttons()

    def _render_restore_status(self) -> None:
        state = str(self._restore.get("state") or "")
        parts = [_RESTORE_STATES.get(state, f"Restore status: {state or 'unknown'}.")]
        pending = self._restore.get("pending")
        if isinstance(pending, list) and pending:
            parts.append("Waiting for: " + ", ".join(str(item) for item in pending) + ".")
        for key in ("errors", "warnings"):
            items = self._restore.get(key)
            if isinstance(items, list) and items:
                parts.append("; ".join(str(item) for item in items) + ".")
        self.restore_status_label.setText(" ".join(parts))

    def refresh(self) -> None:
        if self._busy:
            self._refresh_pending = True
            return
        self._set_busy(True)
        try:
            calls = {
                "profiles": self._controller.list_profiles(),
                "auto": self._controller.get_auto_switch(),
                "boot": self._controller.get_boot_restore(),
                "restore": self._controller.get_restore_status(),
            }
        except Exception as exc:
            self._on_refresh_failed(str(exc))
            return
        results: dict[str, Any] = {}
        errors: list[str] = []
        lock = threading.Lock()

        def collect(name: str, future: Future[Any]) -> None:
            try:
                value, error = future.result(), None
            except BaseException as exc:
                value, error = None, str(exc)
            with lock:
                results[name] = value
                if error is not None:
                    errors.append(error)
                finished = len(results) == len(calls)
            if not finished:
                return
            if errors:
                self._safe_emit(self.refresh_failed, errors[0])
            else:
                self._safe_emit(self.refresh_finished, results)

        for name, future in calls.items():
            future.add_done_callback(lambda done, key=name: collect(key, done))

    def _on_refresh_finished(self, payload: object) -> None:
        data = payload if isinstance(payload, dict) else {}
        # An unsaved choice survives a refresh that some other client triggered.
        rules = self._rules() if self._loaded and self._rules() != self._auto else None
        boot_choice = self._boot_choice()
        keep_boot = self._loaded and boot_choice != self._boot.get("profile")
        profiles = data.get("profiles")
        self._profiles = copy.deepcopy(profiles) if isinstance(profiles, list) else []
        self._auto, self._boot, self._restore = (
            copy.deepcopy(value) if isinstance(value := data.get(key), dict) else {}
            for key in ("auto", "boot", "restore")
        )
        self._loaded = True
        self._fill_list()
        self._fill_rules(self._auto if rules is None else rules)
        self._fill_combo(
            self.restore_profile_combo, boot_choice if keep_boot else self._boot.get("profile")
        )
        self._render_restore_status()
        self._finish()

    def _on_refresh_failed(self, message: str) -> None:
        self._report_error(f"Could not load profiles: {message}")
        if not self._loaded:
            self.profile_detail_label.setText("Profiles could not be loaded.")
        self._finish()

    def _finish(self) -> None:
        self._set_busy(False)
        if self._refresh_pending:
            self._refresh_pending = False
            self.refresh()

    # -- operations ------------------------------------------------------------

    def _run(
        self,
        operation: str,
        progress: str,
        call: Callable[[], Future[Any]],
        **meta: Any,
    ) -> None:
        if self._busy:
            return
        self._set_busy(True)
        self.notice.clear()
        self.set_status(progress, keep=True)
        try:
            future = call()
        except Exception as exc:
            self._on_operation_failed(str(exc))
            return

        def done(result_future: Future[Any]) -> None:
            try:
                result = result_future.result()
            except BaseException as exc:
                self._safe_emit(self.operation_failed, str(exc))
                return
            self._safe_emit(
                self.operation_finished, operation, {"result": result, "meta": meta}
            )

        future.add_done_callback(done)

    def _apply_selected(self) -> None:
        profile = self._selected()
        if profile is not None:
            name = str(profile["name"])
            self._run(
                "apply",
                "Applying…",
                lambda: self._controller.apply_profile(name, False),
                name=name,
            )

    def _delete_selected(self) -> None:
        profile = self._selected()
        if profile is None or profile.get("builtin"):
            return
        name = str(profile["name"])
        self._run(
            "delete",
            "Deleting…",
            lambda: self._controller.delete_profile(name),
            profile=copy.deepcopy(profile),
        )

    def _undo_delete(self, profile: Mapping[str, Any]) -> None:
        name = str(profile["name"])
        data = {
            "schema_version": profile.get("schema_version", 1),
            "modules": copy.deepcopy(profile.get("modules") or {}),
        }
        self._run(
            "save",
            "Restoring…",
            lambda: self._controller.save_profile(name, data),
            text=f"Restored {name}",
        )

    def _save_current_clicked(self) -> None:
        if self._current_settings is None:
            return
        text, ok = QInputDialog.getText(
            self,
            "Save current settings",
            "Profile name (small letters, digits, - and _):",
            QLineEdit.EchoMode.Normal,
            "",
        )
        if ok:
            self._save_current(text)

    def _save_current(self, text: str) -> None:
        name = suggest_name(text)
        if not name:
            self._report_error("Enter a profile name with letters or digits.")
            return
        if any(item.get("name") == name for item in self._profiles):
            self._report_error(f"A profile named {name} already exists. Choose another name.")
            return
        modules = copy.deepcopy(dict(self._current_settings() if self._current_settings else {}))
        if not modules:
            self._report_error("There are no known settings to save yet.")
            return
        self._run(
            "save",
            "Saving…",
            lambda: self._controller.save_profile(
                name, {"schema_version": 1, "modules": modules}
            ),
            text=f"Saved {name}",
        )

    def _export_clicked(self) -> None:
        profile = self._selected()
        if profile is None:
            return
        name = str(profile["name"])
        path, _selected = QFileDialog.getSaveFileName(
            self, "Export profile", f"{name}.toml", "TOML files (*.toml)"
        )
        if path:
            self._export_profile_to(name, path)

    def _export_profile_to(self, name: str, path: str) -> None:
        self._run(
            "export",
            "Exporting…",
            lambda: self._controller.export_profile(name),
            name=name,
            path=path,
        )

    def _import_clicked(self) -> None:
        path, _selected = QFileDialog.getOpenFileName(
            self, "Import profile", "", "TOML files (*.toml)"
        )
        if not path:
            return
        text, ok = QInputDialog.getText(
            self,
            "Import profile",
            "Profile name (small letters, digits, - and _):",
            QLineEdit.EchoMode.Normal,
            suggest_name(Path(path).stem),
        )
        if not ok:
            return
        name = suggest_name(text)
        if not name:
            self._report_error("Enter a profile name with letters or digits.")
            return
        try:
            if Path(path).stat().st_size > MAX_IMPORT_BYTES:
                self._report_error(f"The file is too large (limit {MAX_IMPORT_BYTES} bytes).")
                return
            toml_text = Path(path).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            self._report_error(f"Could not read the file: {exc}")
            return
        self._import_profile_text(name, toml_text)

    def _import_profile_text(self, name: str, toml_text: str) -> None:
        if len(toml_text.encode("utf-8", errors="replace")) > MAX_IMPORT_BYTES:
            self._report_error(f"The file is too large (limit {MAX_IMPORT_BYTES} bytes).")
            return
        self._run(
            "save",
            "Importing…",
            lambda: self._controller.import_profile(name, toml_text),
            text=f"Imported {name}",
        )

    def _save_automation(self) -> None:
        rules = self._rules()
        self._run(
            "auto", "Saving…", lambda: self._controller.set_auto_switch(rules), rules=rules
        )

    def _save_boot_restore(self) -> None:
        modules = self._boot.get("modules")
        config = {
            "profile": self._boot_choice(),
            "modules": copy.deepcopy(modules) if isinstance(modules, dict) else {},
        }
        self._run(
            "boot", "Saving…", lambda: self._controller.set_boot_restore(config), config=config
        )

    def _clear_boot_restore(self) -> None:
        self._run("clear_boot", "Saving…", self._controller.clear_boot_restore)

    def _on_operation_finished(self, operation: str, payload: object) -> None:
        data = payload if isinstance(payload, dict) else {}
        raw_result, meta = data.get("result"), data.get("meta") or {}
        result = raw_result if isinstance(raw_result, dict) else {}
        if operation == "apply":
            self._show_apply_result(str(meta.get("name")), result)
            self._refresh_pending = True
        elif operation == "delete":
            profile = meta["profile"]
            self._profiles = [p for p in self._profiles if p.get("name") != profile["name"]]
            self._fill_list()
            self.set_status("")
            self.notice.show_message(
                "info",
                f"Deleted {profile['name']}.",
                [("Undo", lambda: self._undo_delete(profile)), ("Dismiss", self.notice.clear)],
            )
            self._refresh_pending = True
        elif operation == "export":
            try:
                Path(meta["path"]).write_text(str(result.get("toml") or ""), encoding="utf-8")
            except OSError as exc:
                self._report_error(f"Could not write the file: {exc}")
            else:
                self.set_status(f"Exported {meta['name']}")
        elif operation == "save":
            self.set_status(str(meta.get("text") or "Saved"))
            self._refresh_pending = True
        elif operation == "auto":
            self._auto = copy.deepcopy(meta["rules"])
            self.set_status("Rules saved")
        elif operation in {"boot", "clear_boot"}:
            self._boot = copy.deepcopy(meta["config"] if operation == "boot" else result)
            self._fill_combo(self.restore_profile_combo, self._boot.get("profile"))
            self.set_status("Saved" if operation == "boot" else "Using the system default")
        self._finish()

    def _show_apply_result(self, name: str, result: Mapping[str, Any]) -> None:
        errors, warnings = (
            [str(item) for item in value] if isinstance(value := result.get(key), list) else []
            for key in ("errors", "warnings")
        )
        self.set_status("")
        dismiss = [("Dismiss", self.notice.clear)]
        if errors:
            lead = "Applied only part of" if result.get("results") else "Could not apply"
            self.notice.show_message(
                "error", f"{lead} {name}. " + "; ".join(errors + warnings), dismiss
            )
        elif not result.get("results"):
            text = "; ".join(warnings) or "It has no settings for this laptop."
            self.notice.show_message("info", f"{name} changed nothing. {text}", dismiss)
        elif warnings:
            self.notice.show_message("info", f"Applied {name}. " + "; ".join(warnings), dismiss)
        else:
            self.set_status(f"Applied {name}")

    def _on_operation_failed(self, message: str) -> None:
        self._report_error(message)
        self._finish()
