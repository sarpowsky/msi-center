"""PyQt6 Profiles & Automation page."""

from __future__ import annotations

import copy
from concurrent.futures import Future
from pathlib import Path
from typing import Any

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

_NONE = "(none)"
MAX_IMPORT_BYTES = 64 * 1024


class ProfilesPage(QWidget):
    refresh_finished = pyqtSignal(object)  # type: ignore[call-arg]
    refresh_failed = pyqtSignal(str)  # type: ignore[call-arg]
    operation_finished = pyqtSignal(str, object)  # type: ignore[call-arg]
    operation_failed = pyqtSignal(str)  # type: ignore[call-arg]
    external_refresh = pyqtSignal()  # type: ignore[call-arg]

    def __init__(self, controller: Any) -> None:
        super().__init__()
        self._controller = controller
        self._profiles: list[dict[str, Any]] = []
        self._auto: dict[str, Any] = {}
        self._boot: dict[str, Any] = {}
        self._boot_modules: dict[str, Any] = {}
        self._restore: dict[str, Any] = {}
        self._busy = False
        self._refresh_pending = False
        self._alive = True
        self._export_path: str | None = None

        self.destroyed.connect(self._on_destroyed)
        self.refresh_finished.connect(self._on_refresh_finished)
        self.refresh_failed.connect(self._on_refresh_failed)
        self.operation_finished.connect(self._on_operation_finished)
        self.operation_failed.connect(self._on_operation_failed)
        self.external_refresh.connect(self._on_external_refresh)

        subscribe = getattr(controller, "subscribe_refresh", None)
        if callable(subscribe):
            subscribe(self._notify_refresh)

        layout = QVBoxLayout(self)
        title = QLabel("Profiles & Automation")
        title.setStyleSheet("font-weight: bold; font-size: 16px;")
        layout.addWidget(title)

        profiles_group = QGroupBox("Profiles")
        profiles_layout = QVBoxLayout(profiles_group)
        self.profile_list = QListWidget()
        self.profile_list.currentRowChanged.connect(self._update_selection)
        profiles_layout.addWidget(self.profile_list)
        self.profile_detail_label = QLabel()
        self.profile_detail_label.setWordWrap(True)
        profiles_layout.addWidget(self.profile_detail_label)
        profile_buttons = QHBoxLayout()
        self.apply_btn = QPushButton("Apply")
        self.apply_btn.clicked.connect(self._apply_selected)
        self.delete_btn = QPushButton("Delete")
        self.delete_btn.clicked.connect(self._delete_selected)
        self.export_btn = QPushButton("Export TOML...")
        self.export_btn.clicked.connect(self._export_clicked)
        self.import_btn = QPushButton("Import TOML...")
        self.import_btn.clicked.connect(self._import_clicked)
        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.clicked.connect(self.refresh)
        for button in (
            self.apply_btn,
            self.delete_btn,
            self.export_btn,
            self.import_btn,
            self.refresh_btn,
        ):
            profile_buttons.addWidget(button)
        profiles_layout.addLayout(profile_buttons)
        layout.addWidget(profiles_group)

        auto_group = QGroupBox("Auto-switch")
        auto_layout = QVBoxLayout(auto_group)
        self.ac_combo = self._add_combo_row(auto_layout, "On AC:")
        self.battery_combo = self._add_combo_row(auto_layout, "On battery:")
        self.ppd_power_saver_combo = self._add_combo_row(
            auto_layout, "PPD power-saver:"
        )
        self.ppd_balanced_combo = self._add_combo_row(auto_layout, "PPD balanced:")
        self.ppd_performance_combo = self._add_combo_row(
            auto_layout, "PPD performance:"
        )
        self.save_auto_btn = QPushButton("Save automation")
        self.save_auto_btn.clicked.connect(self._save_automation)
        auto_layout.addWidget(self.save_auto_btn)
        layout.addWidget(auto_group)

        boot_group = QGroupBox("Boot / resume restore")
        boot_layout = QVBoxLayout(boot_group)
        boot_row = QHBoxLayout()
        boot_row.addWidget(QLabel("Restore profile:"))
        self.restore_profile_combo = QComboBox()
        boot_row.addWidget(self.restore_profile_combo, 1)
        boot_layout.addLayout(boot_row)
        boot_buttons = QHBoxLayout()
        self.save_boot_btn = QPushButton("Save boot restore")
        self.save_boot_btn.clicked.connect(self._save_boot_restore)
        self.clear_boot_btn = QPushButton("Clear API-set restore")
        self.clear_boot_btn.clicked.connect(self._clear_boot_restore)
        boot_buttons.addWidget(self.save_boot_btn)
        boot_buttons.addWidget(self.clear_boot_btn)
        boot_layout.addLayout(boot_buttons)
        self.restore_status_label = QLabel("Restore status: unknown")
        self.restore_status_label.setWordWrap(True)
        boot_layout.addWidget(self.restore_status_label)
        layout.addWidget(boot_group)

        self.status_label = QLabel("Ready")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)
        layout.addStretch(1)
        self._update_buttons()
        self.refresh()

    def _add_combo_row(self, layout: QVBoxLayout, label: str) -> QComboBox:
        row = QHBoxLayout()
        row.addWidget(QLabel(label))
        combo = QComboBox()
        row.addWidget(combo, 1)
        layout.addLayout(row)
        return combo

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

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._update_buttons()

    def _update_buttons(self) -> None:
        name = self._selected_name()
        profile = self._find_profile(name) if name is not None else None
        self.apply_btn.setEnabled((not self._busy) and profile is not None)
        self.delete_btn.setEnabled(
            (not self._busy) and profile is not None and not bool(profile.get("builtin"))
        )
        self.export_btn.setEnabled((not self._busy) and profile is not None)
        self.import_btn.setEnabled(not self._busy)
        self.refresh_btn.setEnabled(not self._busy)
        self.save_auto_btn.setEnabled(not self._busy)
        self.save_boot_btn.setEnabled(not self._busy)
        self.clear_boot_btn.setEnabled(not self._busy)

    def _selected_name(self) -> str | None:
        item = self.profile_list.currentItem()
        if item is None:
            return None
        data = item.data(Qt.ItemDataRole.UserRole)
        return str(data) if data is not None else str(item.text())

    def _find_profile(self, name: str) -> dict[str, Any] | None:
        for profile in self._profiles:
            if profile.get("name") == name:
                return profile
        return None

    def _profile_names(self) -> list[str]:
        return [str(item.get("name")) for item in self._profiles if item.get("name")]

    def _fill_combo(self, combo: QComboBox, current: str | None) -> None:
        combo.blockSignals(True)
        combo.clear()
        combo.addItem(_NONE)
        for name in self._profile_names():
            combo.addItem(name)
        index = combo.findText(current) if current else 0
        combo.setCurrentIndex(index if index >= 0 else 0)
        combo.blockSignals(False)

    def _apply_profiles_to_widgets(self, selected: str | None = None) -> None:
        current = selected or self._selected_name()
        self.profile_list.blockSignals(True)
        self.profile_list.clear()
        for profile in self._profiles:
            name = str(profile.get("name"))
            label = name + (" (active)" if profile.get("active") else "")
            self.profile_list.addItem(label)
            item = self.profile_list.item(self.profile_list.count() - 1)
            if item is not None:
                item.setData(Qt.ItemDataRole.UserRole, name)
        target_row = 0
        if current is not None:
            for row, profile in enumerate(self._profiles):
                if profile.get("name") == current:
                    target_row = row
                    break
        if self._profiles:
            self.profile_list.setCurrentRow(
                target_row if target_row < len(self._profiles) else 0
            )
        self.profile_list.blockSignals(False)
        self._update_selection()
        self._fill_combo(self.ac_combo, self._auto.get("on_ac"))
        self._fill_combo(self.battery_combo, self._auto.get("on_battery"))
        ppd = self._auto.get("on_ppd_profile")
        ppd_map = ppd if isinstance(ppd, dict) else {}
        self._fill_combo(self.ppd_power_saver_combo, ppd_map.get("power-saver"))
        self._fill_combo(self.ppd_balanced_combo, ppd_map.get("balanced"))
        self._fill_combo(self.ppd_performance_combo, ppd_map.get("performance"))
        boot_profile = self._boot.get("profile")
        self._fill_combo(
            self.restore_profile_combo,
            str(boot_profile) if isinstance(boot_profile, str) else None,
        )
        self._update_buttons()

    def _render_restore_status(self) -> None:
        state = str(self._restore.get("state") or "unknown")
        parts = [f"Restore status: {state}"]
        pending = self._restore.get("pending")
        if isinstance(pending, list) and pending:
            parts.append("pending: " + ", ".join(str(item) for item in pending))
        errors = self._restore.get("errors")
        if isinstance(errors, list) and errors:
            parts.append("errors: " + "; ".join(str(item) for item in errors))
        self.restore_status_label.setText(" | ".join(parts))

    def refresh(self) -> None:
        if self._busy:
            self._refresh_pending = True
            return
        self._set_busy(True)
        results: dict[str, Any] = {}
        errors: list[Exception] = []
        emitted = {"done": False}

        def check() -> None:
            if emitted["done"] or len(results) + len(errors) < 4:
                return
            emitted["done"] = True
            if errors:
                self._safe_emit(self.refresh_failed, str(errors[0]))
            else:
                self._safe_emit(self.refresh_finished, results)

        try:
            calls = {
                "profiles": self._controller.list_profiles(),
                "auto": self._controller.get_auto_switch(),
                "boot": self._controller.get_boot_restore(),
                "restore": self._controller.get_restore_status(),
            }
        except Exception as exc:
            self._set_busy(False)
            self.status_label.setText(f"Error: {exc}")
            return

        def handler(name: str) -> Any:
            def done(future: Future[Any]) -> None:
                if not self._alive:
                    return
                try:
                    results[name] = future.result()
                except Exception as exc:
                    errors.append(exc)
                check()

            return done

        for name, future in calls.items():
            future.add_done_callback(handler(name))

    def _on_refresh_finished(self, payload: object) -> None:
        if not isinstance(payload, dict):
            self._set_busy(False)
            return
        self._profiles = copy.deepcopy(payload.get("profiles", []))
        auto = payload.get("auto")
        self._auto = copy.deepcopy(auto) if isinstance(auto, dict) else {}
        boot = payload.get("boot")
        self._boot = copy.deepcopy(boot) if isinstance(boot, dict) else {}
        modules = self._boot.get("modules")
        self._boot_modules = copy.deepcopy(modules) if isinstance(modules, dict) else {}
        restore = payload.get("restore")
        self._restore = copy.deepcopy(restore) if isinstance(restore, dict) else {}
        self._apply_profiles_to_widgets()
        self._render_restore_status()
        self._set_busy(False)
        self._maybe_pending_refresh()

    def _on_refresh_failed(self, message: str) -> None:
        self._set_busy(False)
        self.status_label.setText(f"Error: {message}")
        self._maybe_pending_refresh()

    def _maybe_pending_refresh(self) -> None:
        if self._refresh_pending and not self._busy:
            self._refresh_pending = False
            self.refresh()

    def _update_selection(self, *_args: object) -> None:
        name = self._selected_name()
        profile = self._find_profile(name) if name is not None else None
        if profile is None:
            self.profile_detail_label.setText("No profile selected")
        else:
            kind = "builtin" if profile.get("builtin") else "custom"
            active = "yes" if profile.get("active") else "no"
            lines = [
                f"Profile: {profile.get('name')}",
                f"Type: {kind}",
                f"Active: {active}",
                f"Schema version: {profile.get('schema_version', 1)}",
            ]
            modules = profile.get("modules")
            if isinstance(modules, dict) and modules:
                for module_name, settings in modules.items():
                    rendered = ", ".join(
                        f"{key}={value}" for key, value in settings.items()
                    )
                    lines.append(f"  {module_name}: {rendered}")
            else:
                lines.append("  (no module settings)")
            self.profile_detail_label.setText("\n".join(lines))
        self._update_buttons()

    def _watch_operation(
        self,
        operation: str,
        future: Future[Any],
        meta: dict[str, Any] | None = None,
    ) -> None:
        payload_meta = dict(meta or {})

        def done(result_future: Future[Any]) -> None:
            if not self._alive:
                return
            try:
                result = result_future.result()
            except Exception as exc:
                self._safe_emit(self.operation_failed, str(exc))
                return
            self._safe_emit(
                self.operation_finished,
                operation,
                {"result": result, "meta": payload_meta},
            )

        future.add_done_callback(done)

    def _apply_selected(self) -> None:
        if self._busy:
            return
        name = self._selected_name()
        if name is None:
            return
        self._set_busy(True)
        self.status_label.setText("Applying profile...")
        try:
            future = self._controller.apply_profile(name, False)
        except Exception as exc:
            self._set_busy(False)
            self.status_label.setText(f"Error: {exc}")
            return
        self._watch_operation("apply", future, {"name": name})

    def _delete_selected(self) -> None:
        if self._busy:
            return
        name = self._selected_name()
        profile = self._find_profile(name) if name is not None else None
        if name is None or profile is None or profile.get("builtin"):
            return
        self._set_busy(True)
        self.status_label.setText("Deleting profile...")
        try:
            future = self._controller.delete_profile(name)
        except Exception as exc:
            self._set_busy(False)
            self.status_label.setText(f"Error: {exc}")
            return
        self._watch_operation("delete", future, {"name": name})

    def _export_profile_to(self, name: str, path: str) -> None:
        if self._busy:
            return
        self._export_path = path
        self._set_busy(True)
        self.status_label.setText("Exporting profile...")
        try:
            future = self._controller.export_profile(name)
        except Exception as exc:
            self._set_busy(False)
            self.status_label.setText(f"Error: {exc}")
            return
        self._watch_operation("export", future, {"name": name, "path": path})

    def _export_clicked(self) -> None:
        name = self._selected_name()
        if name is None:
            return
        path, _selected = QFileDialog.getSaveFileName(
            self, "Export profile", f"{name}.toml", "TOML files (*.toml)"
        )
        if path:
            self._export_profile_to(name, path)

    def _import_profile_text(self, name: str, toml_text: str) -> None:
        if self._busy:
            return
        if len(toml_text.encode("utf-8", errors="replace")) > MAX_IMPORT_BYTES:
            self.status_label.setText(
                f"Error: profile TOML too large (max {MAX_IMPORT_BYTES} bytes)"
            )
            return
        self._set_busy(True)
        self.status_label.setText("Importing profile...")
        try:
            future = self._controller.import_profile(name, toml_text)
        except Exception as exc:
            self._set_busy(False)
            self.status_label.setText(f"Error: {exc}")
            return
        self._watch_operation("import", future, {"name": name})

    def _import_clicked(self) -> None:
        path, _selected = QFileDialog.getOpenFileName(
            self, "Import profile", "", "TOML files (*.toml)"
        )
        if not path:
            return
        name, ok = QInputDialog.getText(
            self,
            "Import profile",
            "Profile name:",
            QLineEdit.EchoMode.Normal,
            "",
        )
        if not ok or not name:
            return
        try:
            if Path(path).stat().st_size > MAX_IMPORT_BYTES:
                self.status_label.setText(
                    f"Error: profile TOML too large (max {MAX_IMPORT_BYTES} bytes)"
                )
                return
            text = Path(path).read_text(encoding="utf-8")
        except OSError as exc:
            self.status_label.setText(f"Error: {exc}")
            return
        self._import_profile_text(name, text)

    def _save_automation(self) -> None:
        if self._busy:
            return
        rules: dict[str, Any] = {}
        ac = self.ac_combo.currentText()
        battery = self.battery_combo.currentText()
        if ac and ac != _NONE:
            rules["on_ac"] = ac
        if battery and battery != _NONE:
            rules["on_battery"] = battery
        ppd: dict[str, str] = {}
        for key, combo in (
            ("power-saver", self.ppd_power_saver_combo),
            ("balanced", self.ppd_balanced_combo),
            ("performance", self.ppd_performance_combo),
        ):
            value = combo.currentText()
            if value and value != _NONE:
                ppd[key] = value
        if ppd:
            rules["on_ppd_profile"] = ppd
        self._set_busy(True)
        self.status_label.setText("Saving automation rules...")
        try:
            future = self._controller.set_auto_switch(rules)
        except Exception as exc:
            self._set_busy(False)
            self.status_label.setText(f"Error: {exc}")
            return
        self._watch_operation("auto", future, {"rules": rules})

    def _clear_boot_restore(self) -> None:
        if self._busy:
            return
        self._set_busy(True)
        self.status_label.setText("Clearing API-set boot restore...")
        try:
            future = self._controller.clear_boot_restore()
        except Exception as exc:
            self._set_busy(False)
            self.status_label.setText(f"Error: {exc}")
            return
        self._watch_operation("clear_boot", future)

    def _save_boot_restore(self) -> None:
        if self._busy:
            return
        selected = self.restore_profile_combo.currentText()
        config = {
            "profile": None if selected in {"", _NONE} else selected,
            "modules": copy.deepcopy(self._boot_modules),
        }
        self._set_busy(True)
        self.status_label.setText("Saving boot restore...")
        try:
            future = self._controller.set_boot_restore(config)
        except Exception as exc:
            self._set_busy(False)
            self.status_label.setText(f"Error: {exc}")
            return
        self._watch_operation("boot", future, {"config": config})

    def _remove_profile_locally(self, name: str) -> None:
        self._profiles = [item for item in self._profiles if item.get("name") != name]
        self._apply_profiles_to_widgets()

    def _on_operation_finished(self, operation: str, payload: object) -> None:
        if not isinstance(payload, dict):
            self._set_busy(False)
            return
        result = payload.get("result")
        meta = payload.get("meta")
        meta_dict = meta if isinstance(meta, dict) else {}
        self._set_busy(False)
        if operation == "apply":
            result_dict = result if isinstance(result, dict) else {}
            errors = result_dict.get("errors", [])
            warnings = result_dict.get("warnings", [])
            name = str(meta_dict.get("name") or result_dict.get("profile") or "")
            warning_text = (
                " | warnings: " + "; ".join(str(item) for item in warnings)
                if isinstance(warnings, list) and warnings
                else ""
            )
            if isinstance(errors, list) and errors:
                self.status_label.setText(
                    "Error: " + "; ".join(str(item) for item in errors) + warning_text
                )
            elif not result_dict.get("results"):
                self.status_label.setText(
                    f"No settings applied: {name}{warning_text}"
                )
            else:
                self.status_label.setText(f"Applied profile: {name}{warning_text}")
        elif operation == "delete":
            name = str(meta_dict.get("name") or "")
            self._remove_profile_locally(name)
            self.status_label.setText(f"Deleted profile: {name}")
        elif operation == "export":
            exported = result if isinstance(result, dict) else {}
            toml_text = str(exported.get("toml") or "")
            path = str(meta_dict.get("path") or self._export_path or "")
            try:
                Path(path).write_text(toml_text, encoding="utf-8")
            except OSError as exc:
                self.status_label.setText(f"Error: {exc}")
                return
            self.status_label.setText(
                f"Exported profile {meta_dict.get('name')} to {path}"
            )
        elif operation == "import":
            name = str(meta_dict.get("name") or "")
            self.status_label.setText(f"Imported profile: {name}")
            self.refresh()
        elif operation == "auto":
            rules = meta_dict.get("rules")
            if isinstance(rules, dict):
                self._auto = copy.deepcopy(rules)
            self.status_label.setText("Automation rules saved")
        elif operation == "boot":
            config = meta_dict.get("config")
            if isinstance(config, dict):
                self._boot = copy.deepcopy(config)
                modules = config.get("modules")
                self._boot_modules = (
                    copy.deepcopy(modules) if isinstance(modules, dict) else {}
                )
            self.status_label.setText("Boot restore saved")
        elif operation == "clear_boot":
            cleared = result if isinstance(result, dict) else {}
            self._boot = copy.deepcopy(cleared)
            modules = cleared.get("modules")
            self._boot_modules = (
                copy.deepcopy(modules) if isinstance(modules, dict) else {}
            )
            boot_profile = self._boot.get("profile")
            self._fill_combo(
                self.restore_profile_combo,
                str(boot_profile) if isinstance(boot_profile, str) else None,
            )
            self.status_label.setText("Boot restore cleared")
        self._maybe_pending_refresh()

    def _on_operation_failed(self, message: str) -> None:
        self._set_busy(False)
        self.status_label.setText(f"Error: {message}")
        self._maybe_pending_refresh()
