"""Apps: everything that runs, with its CPU, memory and GPU use."""

from __future__ import annotations

from typing import Any

from PyQt6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QSortFilterProxyModel,
    Qt,
)
from PyQt6.QtGui import QHideEvent, QResizeEvent, QShowEvent
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QBoxLayout,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QTreeView,
)

from msi_center.clients.gui.activity import Activity, App
from msi_center.clients.gui.apps_panel import (
    ActivityMonitor,
    confirm_close,
    gpu_measured,
    percent_text,
    size_text_short,
)
from msi_center.clients.gui.widgets import Page, Segmented, button

_COLUMNS = ("App", "CPU", "Memory", "GPU")
_NAME, _CPU, _MEMORY, _GPU = range(4)
_SORT_ROLE = int(Qt.ItemDataRole.UserRole)
_APP_ROLE = _SORT_ROLE + 1
_RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
_NO_PARENT = QModelIndex()


class AppsModel(QAbstractTableModel):
    """Updates rows in place, so the selection and the scroll position stay."""

    def __init__(self) -> None:
        super().__init__()
        self._apps: list[App] = []
        self._sorted = (_CPU, Qt.SortOrder.DescendingOrder)

    def update(self, apps: tuple[App, ...]) -> None:
        fresh = {(app.pid, app.started): app for app in apps}
        for row in range(len(self._apps) - 1, -1, -1):
            old = self._apps[row]
            new = fresh.pop((old.pid, old.started), None)
            if new is None:
                self.beginRemoveRows(_NO_PARENT, row, row)
                del self._apps[row]
                self.endRemoveRows()
            else:
                self._apps[row] = new
        if self._apps:
            self.dataChanged.emit(
                self.index(0, 0), self.index(len(self._apps) - 1, len(_COLUMNS) - 1)
            )
        if fresh:
            first = len(self._apps)
            self.beginInsertRows(_NO_PARENT, first, first + len(fresh) - 1)
            self._apps.extend(fresh.values())
            self.endInsertRows()

    def mark_sorted(self, column: int, order: Qt.SortOrder) -> None:
        """An arrow in the text; the one Qt draws covers right-aligned titles."""
        self._sorted = (column, order)
        self.headerDataChanged.emit(Qt.Orientation.Horizontal, 0, len(_COLUMNS) - 1)

    def rowCount(self, parent: QModelIndex = _NO_PARENT) -> int:
        return 0 if parent.isValid() else len(self._apps)

    def columnCount(self, parent: QModelIndex = _NO_PARENT) -> int:
        return 0 if parent.isValid() else len(_COLUMNS)

    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> Any:
        if role == Qt.ItemDataRole.DisplayRole:
            if section != self._sorted[0]:
                return _COLUMNS[section]
            down = self._sorted[1] == Qt.SortOrder.DescendingOrder
            return f"{_COLUMNS[section]} {'↓' if down else '↑'}"
        if role == Qt.ItemDataRole.TextAlignmentRole and section != _NAME:
            return _RIGHT
        if role == Qt.ItemDataRole.InitialSortOrderRole:
            # The first click on a number puts the largest on top.
            ascending = section == _NAME
            return Qt.SortOrder.AscendingOrder if ascending else Qt.SortOrder.DescendingOrder
        return None

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        app, column = self._apps[index.row()], index.column()
        if role == _APP_ROLE:
            return app
        if role == Qt.ItemDataRole.TextAlignmentRole and column != _NAME:
            return _RIGHT
        if role == _SORT_ROLE:
            return (
                app.name.lower(),
                app.cpu_percent or 0.0,
                float(app.memory),
                # Apps without load still sort by their graphics memory.
                app.gpu_percent + app.gpu_memory / 2**50,
            )[column]
        if role == Qt.ItemDataRole.DisplayRole:
            if column == _NAME:
                return app.name
            if column == _CPU:
                return "–" if app.cpu_percent is None else percent_text(app.cpu_percent)
            if column == _MEMORY:
                return size_text_short(app.memory) if app.memory else "–"
            return percent_text(app.gpu_percent) if app.gpu_memory or app.gpu_percent else "–"
        if role == Qt.ItemDataRole.ToolTipRole:
            count = "1 process" if app.processes == 1 else f"{app.processes} processes"
            text = f"{app.name}\n{count}, first process {app.pid}"
            if app.gpu_memory:
                text += f"\n{size_text_short(app.gpu_memory)} graphics memory"
            return text
        return None


class _Filter(QSortFilterProxyModel):
    def __init__(self) -> None:
        super().__init__()
        self.own_only = True
        self.words = ""
        self.setSortRole(_SORT_ROLE)

    def filterAcceptsRow(self, row: int, parent: QModelIndex) -> bool:
        model = self.sourceModel()
        app = model.index(row, 0, parent).data(_APP_ROLE) if model is not None else None
        if not isinstance(app, App) or (self.own_only and not app.own):
            return False
        return self.words in app.name.lower()


class AppsPage(Page):
    def __init__(self, monitor: ActivityMonitor) -> None:
        super().__init__("Apps")
        self.monitor = monitor
        self.apps = AppsModel()
        self.shown = _Filter()
        self.shown.setSourceModel(self.apps)

        self.search = QLineEdit()
        self.search.setPlaceholderText("Search apps")
        self.search.setAccessibleName("Search apps")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        self.scope = Segmented(((True, "Your apps"), (False, "Everything")))
        self.scope.setAccessibleName("Which apps to list")
        self.scope.setToolTip("Everything also lists system services and the kernel")
        self.scope.set_value(True)
        self.scope.selected.connect(self._filter)
        self.close_btn = button("Close app")
        self.close_btn.clicked.connect(self._close)
        self._tools = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self._tools.setSpacing(12)
        self._tools.addWidget(self.search, 1)
        choices = QHBoxLayout()
        choices.setSpacing(12)
        choices.addWidget(self.scope)
        choices.addStretch(1)
        choices.addWidget(self.close_btn)
        self._tools.addLayout(choices)
        self.content.addLayout(self._tools)

        self.table = QTreeView()
        self.table.setObjectName("table")
        self.table.setAccessibleName("Running apps")
        self.table.setModel(self.shown)
        self.table.setRootIsDecorated(False)
        self.table.setItemsExpandable(False)
        self.table.setUniformRowHeights(True)
        self.table.setAllColumnsShowFocus(True)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.table.setMinimumHeight(240)
        header = self.table.header()
        if header is not None:
            header.setStretchLastSection(False)
            header.setSectionsMovable(False)
            header.sortIndicatorChanged.connect(self.apps.mark_sorted)
            header.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
            header.setSectionResizeMode(_NAME, QHeaderView.ResizeMode.Stretch)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(_CPU, Qt.SortOrder.DescendingOrder)
        self.table.setColumnHidden(_GPU, True)
        self.content.addWidget(self.table, 1)
        selection = self.table.selectionModel()
        if selection is not None:
            selection.selectionChanged.connect(self._sync_close)
        monitor.sampled.connect(self.show_activity)
        if monitor.latest is not None:
            self.show_activity(monitor.latest)
        self._sync_close()

    def resizeEvent(self, event: QResizeEvent | None) -> None:
        super().resizeEvent(event)
        # In a small window the search field gets its own line.
        needed = self.scope.sizeHint().width() + self.close_btn.sizeHint().width() + 260
        self._tools.setDirection(
            QBoxLayout.Direction.TopToBottom
            if self.width() < needed
            else QBoxLayout.Direction.LeftToRight
        )

    def showEvent(self, event: QShowEvent | None) -> None:
        super().showEvent(event)
        # Room for the widest usual value, in the font that is set now.
        width = self.table.fontMetrics().horizontalAdvance("under 1%") + 32
        for column in (_CPU, _MEMORY, _GPU):
            self.table.setColumnWidth(column, width)
        self.monitor.set_running(self, True)

    def hideEvent(self, event: QHideEvent | None) -> None:
        super().hideEvent(event)
        self.monitor.set_running(self, False)

    def show_activity(self, activity: Activity) -> None:
        self.apps.update(activity.apps)
        self.table.setColumnHidden(_GPU, not gpu_measured(activity.gpu))
        self._sync_count()
        self._sync_close()

    def _filter(self, _value: object = None) -> None:
        self.shown.own_only = bool(self.scope.value())
        self.shown.words = self.search.text().strip().lower()
        self.shown.invalidate()
        self._sync_count()
        self._sync_close()

    def _sync_count(self) -> None:
        count = self.shown.rowCount()
        self.subtitle_label.setText("1 running" if count == 1 else f"{count} running")

    def selected(self) -> App | None:
        selection = self.table.selectionModel()
        rows = selection.selectedRows() if selection is not None else []
        app = rows[0].data(_APP_ROLE) if rows else None
        return app if isinstance(app, App) else None

    def _sync_close(self, *_args: object) -> None:
        app = self.selected()
        self.close_btn.setEnabled(app is not None and app.closable)
        if app is None:
            tip = "Select an app first"
        elif app.closable:
            tip = f"Ask {app.name} to close"
        else:
            tip = f"{app.name} belongs to the system or to your desktop session"
        self.close_btn.setToolTip(tip)

    def _close(self) -> None:
        app = self.selected()
        if app is not None and app.closable:
            self.box = confirm_close(self, app, self.set_status)
