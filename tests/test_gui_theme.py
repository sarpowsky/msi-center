from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtGui import QColor, QPalette

from msi_center.clients.gui.theme import DARK, LIGHT, Tokens, palette_is_dark, stylesheet


def _contrast(first: str, second: str) -> float:
    def luminance(color: str) -> float:
        channels = [int(color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

    low, high = sorted((luminance(first), luminance(second)))
    return (high + 0.05) / (low + 0.05)


@pytest.mark.parametrize("theme", [LIGHT, DARK], ids=["light", "dark"])
def test_text_and_control_contrast(theme: Tokens) -> None:
    for ground in (theme.background, theme.surface, theme.raised):
        assert _contrast(theme.ink, ground) >= 4.5
        assert _contrast(theme.ink_soft, ground) >= 4.5
    assert _contrast(theme.on_ink, theme.ink) >= 4.5
    for kind in ("warning", "error", "success"):
        assert _contrast(getattr(theme, kind), getattr(theme, f"{kind}_ground")) >= 4.5
    for mark in (theme.focus, theme.control_line):
        assert _contrast(mark, theme.surface) >= 3
    for heat in theme.heat:  # pipes and the history line lie on the page itself
        assert _contrast(heat, theme.background) >= 3


def test_dark_desktop_palette_is_recognised_without_a_scheme_hint() -> None:
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor("#202020"))
    palette.setColor(QPalette.ColorRole.WindowText, QColor("#eeeeee"))
    assert palette_is_dark(palette)
    palette.setColor(QPalette.ColorRole.Window, QColor("#fafafa"))
    palette.setColor(QPalette.ColorRole.WindowText, QColor("#111111"))
    assert not palette_is_dark(palette)


def test_text_size_follows_the_desktop_font() -> None:
    assert "font-size: 18px" in stylesheet(LIGHT, 18)
