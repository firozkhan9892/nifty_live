"""Project Alpha visual theme — colors, fonts, and spacing.

Central place for branding so every wizard screen stays consistent.
"""

from __future__ import annotations

from typing import Any

import customtkinter as ctk

from alpha._version import __version__

APP_NAME = "Project Alpha"
APP_TAGLINE = "Institutional-grade signals for Indian markets"
APP_VERSION = __version__

# Window title shown in the title bar / taskbar.
WINDOW_TITLE = f"{APP_NAME} v{APP_VERSION} — {APP_TAGLINE}"

# ---------------------------------------------------------------------------
# Color palette (dark, financial-terminal aesthetic)
# ---------------------------------------------------------------------------
COLORS = {
    "bg": "#0F172A",          # deep navy
    "surface": "#1E293B",     # card / panel background
    "surface_hover": "#293548",
    "border": "#334155",
    "fg": "#F8FAFC",          # primary text
    "fg_alt": "#E2E8F0",
    "muted": "#94A3B8",       # secondary text
    "accent": "#2563EB",      # brand blue
    "accent_hover": "#3B82F6",
    "success": "#22C55E",
    "warning": "#F59E0B",
    "danger": "#EF4444",
    "input_bg": "#0B1220",
}

# ---------------------------------------------------------------------------
# Typography (Segoe UI is the default Windows UI font)
# ---------------------------------------------------------------------------
FONT_TITLE = ("Segoe UI", 22, "bold")
FONT_HEADING = ("Segoe UI", 15, "bold")
FONT_SUBHEADING = ("Segoe UI", 13, "bold")
FONT_BODY = ("Segoe UI", 12)
FONT_SMALL = ("Segoe UI", 10)
FONT_TINY = ("Segoe UI", 9)

# ---------------------------------------------------------------------------
# Spacing scale (multiples of 4)
# ---------------------------------------------------------------------------
SPACING = {
    "xs": 4,
    "sm": 8,
    "md": 12,
    "lg": 16,
    "xl": 24,
    "xxl": 32,
    "section": 40,
}

CONTENT_WIDTH = 480


def apply_theme() -> None:
    """Apply the Project Alpha appearance to CustomTkinter."""
    ctk.set_appearance_mode("dark")
    ctk.set_default_color_theme("blue")


def heading_font(size: int = 15) -> tuple[Any, ...]:
    return ("Segoe UI", size, "bold")


def body_font(size: int = 12) -> tuple[Any, ...]:
    return ("Segoe UI", size)
