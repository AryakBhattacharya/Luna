from __future__ import annotations

from dataclasses import dataclass
from PyQt6.QtGui import QColor, QPalette
from PyQt6.QtWidgets import QApplication


@dataclass(frozen=True)
class ThemeTokens:
    bg: QColor
    surface1: QColor
    surface2: QColor
    elevated: QColor
    primary: QColor
    accent: QColor
    glow: QColor
    text_primary: QColor
    text_secondary: QColor
    border: QColor
    success: QColor
    warn: QColor
    error: QColor
    is_dark: bool


def get_active_theme_tokens() -> ThemeTokens:
    """
    Resolve active theme colors from QApplication palette while preserving
    Luna's Lunar Violet & Midnight Black defaults when no custom palette overrides them.
    """
    app = QApplication.instance()
    pal = app.palette() if app is not None else QPalette()
    win = pal.color(QPalette.ColorRole.Window)
    # Detect whether active palette is dark or light
    is_dark = win.lightness() < 128 if app is not None and win.isValid() else True

    if is_dark:
        bg = QColor("#080A12")
        surface1 = QColor("#111421")
        surface2 = QColor("#171B2B")
        elevated = QColor("#20253A")
        text_primary = QColor("#F4F3FA")
        text_secondary = QColor("#A6A8BC")
        border = QColor("#30344A")
    else:
        bg = win if win.isValid() else QColor("#F5F5FA")
        surface1 = pal.color(QPalette.ColorRole.Base)
        surface2 = bg.darker(104)
        elevated = bg.darker(108)
        text_primary = pal.color(QPalette.ColorRole.WindowText)
        text_secondary = pal.color(QPalette.ColorRole.PlaceholderText)
        border = bg.darker(118)

    # Preserve Luna's Lunar Violet primary accent; ignore Windows system blue (#0078d4/#0078d7)
    hl = pal.color(QPalette.ColorRole.Highlight)
    sys_blues = {"#0078d7", "#0078d4", "#0066cc", "#3399ff"}
    primary = (
        hl
        if (app is not None and hl.isValid() and hl.name().lower() not in sys_blues)
        else QColor("#A78BFA")
    )
    accent = QColor("#C4B5FD") if primary.name().lower() == "#a78bfa" else primary.lighter(118)
    glow = QColor("#D8B4FE") if primary.name().lower() == "#a78bfa" else primary.lighter(132)

    return ThemeTokens(
        bg=bg,
        surface1=surface1,
        surface2=surface2,
        elevated=elevated,
        primary=primary,
        accent=accent,
        glow=glow,
        text_primary=text_primary,
        text_secondary=text_secondary,
        border=border,
        success=QColor("#4ADE80"),
        warn=QColor("#FBBF24"),
        error=QColor("#FB7185"),
        is_dark=is_dark,
    )
