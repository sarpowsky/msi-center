"""Colour tokens and stylesheet for the MSI Center GUI.

The interface itself is neutral: colour is reserved for temperature, keyboard zones and
messages that need attention.
"""

from __future__ import annotations

from dataclasses import dataclass

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QFontInfo, QPalette
from PyQt6.QtWidgets import QApplication


@dataclass(frozen=True)
class Tokens:
    background: str
    surface: str
    raised: str
    line: str
    control_line: str
    ink: str
    ink_soft: str
    ink_disabled: str
    on_ink: str
    focus: str
    warning: str
    warning_ground: str
    error: str
    error_ground: str
    success: str
    success_ground: str
    metal_line: str
    well: str
    blade: str
    heat: tuple[str, ...]  # one colour for each step of HEAT_STEPS


HEAT_STEPS = (35.0, 50.0, 65.0, 78.0, 92.0)

LIGHT = Tokens(
    background="#f1f2f4",
    surface="#ffffff",
    raised="#e8eaed",
    line="#dcdfe3",
    control_line="#878e96",
    ink="#16191d",
    ink_soft="#555c64",
    ink_disabled="#9aa0a7",
    on_ink="#ffffff",
    focus="#1d6cb5",
    warning="#7a4a00",
    warning_ground="#fdf0d5",
    error="#a8231b",
    error_ground="#fbe6e4",
    success="#1b6b3d",
    success_ground="#e0f2e7",
    metal_line="#b3bac1",
    well="#e6e9ec",
    blade="#7d868f",
    heat=("#4f6b80", "#7c766a", "#b8692a", "#d84a1c", "#c42a12"),
)

DARK = Tokens(
    background="#141619",
    surface="#1d2024",
    raised="#2a2e33",
    line="#31363c",
    control_line="#767e87",
    ink="#eceef0",
    ink_soft="#a5acb4",
    ink_disabled="#666d75",
    on_ink="#141619",
    focus="#5fb2f5",
    warning="#f3c26b",
    warning_ground="#332a16",
    error="#ff9a91",
    error_ground="#3a201e",
    success="#74d19b",
    success_ground="#182f22",
    metal_line="#3d444b",
    well="#181b1e",
    blade="#7d868f",
    heat=("#5b7486", "#8b8a7f", "#d08a4a", "#f0642e", "#ff3b1f"),
)


_forced_dark: bool | None = None
_desktop_dark = False


def force_scheme(dark: bool | None) -> None:
    """Pin the scheme (previews and tests); ``None`` follows the desktop again."""
    global _forced_dark
    _forced_dark = dark


def is_dark() -> bool:
    if _forced_dark is not None:
        return _forced_dark
    hints = QApplication.styleHints()
    scheme = hints.colorScheme() if hints is not None else Qt.ColorScheme.Unknown
    if scheme == Qt.ColorScheme.Unknown:
        return _desktop_dark
    return scheme == Qt.ColorScheme.Dark


def palette_is_dark(palette: QPalette) -> bool:
    """Tell a dark palette when the desktop does not announce a scheme (qt6ct, i3)."""
    window = palette.color(QPalette.ColorRole.Window)
    text = palette.color(QPalette.ColorRole.WindowText)
    return window.lightness() < text.lightness()


def tokens() -> Tokens:
    return DARK if is_dark() else LIGHT


def heat_color(celsius: float | None) -> QColor:
    """The colour of a temperature; steel grey when there is no reading."""
    t = tokens()
    if celsius is None:
        return QColor(t.metal_line)
    if celsius <= HEAT_STEPS[0]:
        return QColor(t.heat[0])
    for index in range(1, len(HEAT_STEPS)):
        low, high = HEAT_STEPS[index - 1], HEAT_STEPS[index]
        if celsius <= high:
            share = (celsius - low) / (high - low)
            old, new = QColor(t.heat[index - 1]), QColor(t.heat[index])
            return QColor(
                round(old.red() + (new.red() - old.red()) * share),
                round(old.green() + (new.green() - old.green()) * share),
                round(old.blue() + (new.blue() - old.blue()) * share),
            )
    return QColor(t.heat[-1])


def _palette(t: Tokens) -> QPalette:
    palette = QPalette()
    roles = {
        QPalette.ColorRole.Window: t.background,
        QPalette.ColorRole.Base: t.surface,
        QPalette.ColorRole.AlternateBase: t.raised,
        QPalette.ColorRole.Button: t.surface,
        QPalette.ColorRole.WindowText: t.ink,
        QPalette.ColorRole.Text: t.ink,
        QPalette.ColorRole.ButtonText: t.ink,
        QPalette.ColorRole.ToolTipBase: t.surface,
        QPalette.ColorRole.ToolTipText: t.ink,
        QPalette.ColorRole.PlaceholderText: t.ink_soft,
        QPalette.ColorRole.Highlight: t.ink,
        QPalette.ColorRole.HighlightedText: t.on_ink,
    }
    for role, color in roles.items():
        palette.setColor(role, QColor(color))
    for role in (
        QPalette.ColorRole.WindowText,
        QPalette.ColorRole.Text,
        QPalette.ColorRole.ButtonText,
    ):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor(t.ink_disabled))
    return palette


def stylesheet(t: Tokens, base: int = 14) -> str:
    """Build the stylesheet; ``base`` is the body text size in pixels."""
    return f"""
    QWidget {{ font-size: {base}px; }}
    QMainWindow, QScrollArea, #page, #pageBody {{ background: {t.background}; border: none; }}
    QToolTip {{ background: {t.surface}; color: {t.ink}; border: 1px solid {t.line};
        padding: 4px 6px; }}

    #sidebar {{ background: {t.surface}; border: none; border-right: 1px solid {t.line}; }}
    #navList {{ background: transparent; border: none; outline: none; }}
    #navList::item {{ height: 38px; padding-left: 10px; border-radius: 6px;
        color: {t.ink_soft}; border: 2px solid transparent; }}
    #navList::item:hover {{ background: {t.background}; }}
    #navList::item:selected {{ background: {t.raised}; color: {t.ink}; }}
    #navList::item:selected:focus {{ border-color: {t.focus}; }}

    QLabel {{ background: transparent; }}
    QLabel[role="title"] {{ font-size: {base + 8}px; font-weight: 600; }}
    QLabel[role="heading"] {{ font-size: {base + 1}px; font-weight: 600; }}
    QLabel[role="label"] {{ font-weight: 500; }}
    QLabel[role="soft"] {{ color: {t.ink_soft}; font-size: {base - 1}px; }}
    QLabel[role="figure"] {{ font-size: {base + 6}px; font-weight: 500; }}
    QLabel[role="reading"] {{ font-size: {base * 16 // 7}px; font-weight: 500; }}

    #panel {{ background: transparent; border: none; }}
    #divider {{ background: {t.line}; border: none; }}

    QPushButton {{ background: {t.surface}; color: {t.ink}; border: 1px solid {t.control_line};
        border-radius: 6px; padding: 0 14px; min-height: 32px; }}
    QPushButton:hover {{ background: {t.raised}; }}
    QPushButton:pressed {{ background: {t.line}; }}
    QPushButton:focus {{ border: 2px solid {t.focus}; padding: 0 13px; min-height: 30px; }}
    QPushButton:disabled {{ color: {t.ink_disabled}; border-color: {t.line}; }}
    QPushButton[role="primary"] {{ background: {t.ink}; color: {t.on_ink};
        border-color: {t.ink}; font-weight: 600; }}
    QPushButton[role="primary"]:hover {{ background: {t.ink_soft}; }}
    QPushButton[role="primary"]:focus {{ border: 2px solid {t.focus}; }}
    QPushButton[role="primary"]:disabled {{ background: {t.raised}; color: {t.ink_disabled};
        border-color: {t.raised}; }}
    QPushButton[role="quiet"] {{ background: transparent; border: 2px solid transparent;
        padding: 0 10px; color: {t.ink_soft}; min-height: 30px; }}
    QPushButton[role="quiet"]:hover {{ color: {t.ink}; background: {t.raised}; }}
    QPushButton[role="quiet"]:focus {{ border: 2px solid {t.focus}; }}
    QPushButton[role="quiet"]:disabled {{ color: {t.ink_disabled}; }}
    QPushButton[role="disclosure"] {{ background: transparent; border: 2px solid transparent;
        padding: 0 8px 0 22px; text-align: left; font-weight: 600; min-height: 30px; }}
    QPushButton[role="disclosure"]:hover {{ color: {t.ink_soft}; }}
    QPushButton[role="disclosure"]:focus {{ border: 2px solid {t.focus}; }}

    #segmented {{ background: {t.raised}; border: none; border-radius: 7px; }}
    #segmented QPushButton {{ background: transparent; border: 2px solid transparent;
        border-radius: 5px; padding: 0 10px; min-height: 26px; color: {t.ink_soft}; }}
    #segmented QPushButton:hover {{ color: {t.ink}; }}
    #segmented QPushButton:checked {{ color: {t.on_ink}; }}
    #segmented QPushButton:focus {{ border: 2px solid {t.focus}; }}
    #segmented QPushButton:disabled {{ color: {t.ink_disabled}; }}
    #segmented QPushButton:checked:disabled {{ color: {t.ink_soft}; }}

    QComboBox, QSpinBox, QLineEdit {{ background: {t.surface}; color: {t.ink};
        border: 1px solid {t.control_line}; border-radius: 6px; padding: 0 10px;
        min-height: 32px; selection-background-color: {t.ink};
        selection-color: {t.on_ink}; }}
    QComboBox:focus, QSpinBox:focus, QLineEdit:focus {{ border: 2px solid {t.focus};
        padding: 0 9px; min-height: 30px; }}
    QComboBox:disabled, QSpinBox:disabled, QLineEdit:disabled {{ color: {t.ink_disabled};
        border-color: {t.line}; }}
    QComboBox::drop-down {{ border: none; width: 26px; }}
    QComboBox QAbstractItemView {{ background: {t.surface}; color: {t.ink};
        border: 1px solid {t.line}; outline: none; selection-background-color: {t.raised};
        selection-color: {t.ink}; }}

    QListWidget#rows {{ background: transparent; border: none; outline: none; }}
    QListWidget#rows::item {{ height: 36px; padding: 0 10px; border-radius: 6px;
        border: 2px solid transparent; color: {t.ink}; }}
    QListWidget#rows::item:hover {{ background: {t.surface}; }}
    QListWidget#rows::item:selected {{ background: {t.raised}; }}
    QListWidget#rows::item:selected:focus {{ border-color: {t.focus}; }}

    QTreeView#table {{ background: transparent; border: none; outline: none; }}
    QTreeView#table::item {{ height: 34px; padding: 0 10px; border: none; color: {t.ink}; }}
    QTreeView#table::item:hover {{ background: {t.surface}; }}
    QTreeView#table::item:selected {{ background: {t.raised}; color: {t.ink}; }}
    QTreeView#table QHeaderView, QTreeView#table QHeaderView::section {{
        background: {t.background}; border: none; }}
    QTreeView#table QHeaderView::section {{ color: {t.ink_soft}; padding: 0 13px;
        min-height: 32px; border-bottom: 1px solid {t.line}; }}
    QTreeView#table QHeaderView::up-arrow, QTreeView#table QHeaderView::down-arrow {{
        image: none; width: 0; height: 0; }}
    QTreeView#table QHeaderView::section:hover {{ color: {t.ink}; }}

    QSlider {{ min-height: 28px; }}
    QSlider::groove:horizontal {{ height: 4px; background: {t.raised}; border-radius: 2px; }}
    QSlider::sub-page:horizontal {{ background: {t.ink}; border-radius: 2px; }}
    QSlider::handle:horizontal {{ width: 14px; height: 14px; margin: -7px 0;
        border-radius: 9px; background: {t.surface}; border: 2px solid {t.ink}; }}
    QSlider::handle:horizontal:focus {{ border: 2px solid {t.focus}; background: {t.focus}; }}
    QSlider::sub-page:horizontal:disabled {{ background: {t.line}; }}
    QSlider::handle:horizontal:disabled {{ border-color: {t.ink_disabled}; }}

    QScrollBar:vertical {{ background: transparent; width: 12px; margin: 2px; }}
    QScrollBar::handle:vertical {{ background: {t.line}; border-radius: 4px;
        min-height: 32px; }}
    QScrollBar::handle:vertical:hover {{ background: {t.control_line}; }}
    QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{
        background: none; border: none; height: 0; }}

    #notice {{ border-radius: 8px; border: none; background: {t.raised}; }}
    #notice[kind="warning"] {{ background: {t.warning_ground}; }}
    #notice[kind="error"], #notice[kind="denied"] {{ background: {t.error_ground}; }}
    #notice[kind="success"] {{ background: {t.success_ground}; }}
    #notice[kind="warning"] QLabel {{ color: {t.warning}; }}
    #notice[kind="error"] QLabel, #notice[kind="denied"] QLabel {{ color: {t.error}; }}
    #notice[kind="success"] QLabel {{ color: {t.success}; }}
    """


def apply_theme(app: QApplication) -> None:
    """Apply the current scheme and keep following the desktop's light/dark setting."""

    global _desktop_dark
    _desktop_dark = palette_is_dark(app.palette())
    # Follow a larger desktop font, but never go below a readable size.
    base = max(14, QFontInfo(app.font()).pixelSize())

    def refresh() -> None:
        t = tokens()
        app.setPalette(_palette(t))
        app.setStyleSheet(stylesheet(t, base))

    app.setStyle("Fusion")
    refresh()
    hints = app.styleHints()
    if hints is not None:
        hints.colorSchemeChanged.connect(lambda _scheme: refresh())
