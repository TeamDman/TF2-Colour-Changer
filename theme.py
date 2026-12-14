"""Shared palette, helpers, and button styles for Visor Colour Changer.

Asset paths are resolved relative to the source tree during development and to
PyInstaller's ``_MEIPASS`` folder in the packaged app. ``ICON_PATH`` and
``LOGO_PATH`` remain available for callers that need direct paths.
"""

from __future__ import annotations

import sys
from pathlib import Path

import customtkinter as ctk

# --------------------------------------------------------------------------
# Palette
# --------------------------------------------------------------------------

BG = "#0A0C10"
SIDEBAR_BG = "#0B0E13"
CARD_BG = "#11151C"
CARD_BG_ALT = "#0E1218"
BORDER = "#1F2633"
BORDER_SOFT = "#19202B"
TEXT = "#E9EEF7"
MUTED = "#8C96A8"
DIM = "#5D687B"
FAINT = "#3A4353"
ACCENT = "#5B9DFF"
ACCENT_HOVER = "#79B0FF"
ACCENT_TEXT = "#07101C"
GREEN = "#4ADE80"
AMBER = "#F5C451"
RED = "#F87171"
CH_R = "#E5787C"
CH_G = "#7FD88F"
CH_B = "#6FA8FF"

UI_FONT = "Segoe UI"

ASSETS = Path(__file__).resolve().parent / "assets"
ICON_PATH = ASSETS / "icon.ico"
LOGO_PATH = ASSETS / "logo.png"


def font(size: int, weight: str = "normal", family: str = UI_FONT) -> ctk.CTkFont:
    """Return the app's standard font with the requested size and weight."""
    return ctk.CTkFont(family=family, size=size, weight=weight)


def clamp8(value: int | float) -> int:
    """Round to the nearest integer and clamp it to the 8-bit RGB range."""
    return max(0, min(255, int(round(value))))


def rgb_to_hex(rgb: tuple[int, int, int]) -> str:
    """Format an RGB triple as an uppercase ``#RRGGBB`` string."""
    r, g, b = (clamp8(v) for v in rgb)
    return f"#{r:02X}{g:02X}{b:02X}"


def hex_to_rgb(value: str) -> tuple[int, int, int] | None:
    """Parse ``#RGB`` or ``#RRGGBB``; return ``None`` for invalid input."""
    value = value.strip().lstrip("#").strip()
    if len(value) == 3:
        value = "".join(c * 2 for c in value)
    if len(value) != 6:
        return None
    try:
        return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]
    except ValueError:
        return None


def mix(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    """Blend two colours by ``t`` (0 = ``a``, 1 = ``b``), clamped to RGB."""
    t = max(0.0, min(1.0, t))
    return (
        clamp8(a[0] + (b[0] - a[0]) * t),
        clamp8(a[1] + (b[1] - a[1]) * t),
        clamp8(a[2] + (b[2] - a[2]) * t),
    )


def luminance(rgb: tuple[int, int, int]) -> float:
    """Return relative luminance using the common sRGB weighting."""
    r, g, b = (v / 255.0 for v in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def is_light(rgb: tuple[int, int, int]) -> bool:
    """Return whether relative luminance exceeds the light-colour threshold."""
    return luminance(rgb) > 0.62


def middle_ellipsis(text: str, limit: int) -> str:
    """Shorten text to ``limit`` characters, keeping both ends when possible."""
    if len(text) <= limit:
        return text
    if limit < 8:
        return text[-limit:]
    left = (limit - 1) // 2
    right = limit - left - 1
    return f"{text[:left]}…{text[-right:]}"


def resource_path(relative: str | Path) -> Path:
    """Resolve a bundled asset path in both source and PyInstaller runs."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / relative


def ghost_button(master, text: str, command, **kwargs) -> ctk.CTkButton:
    """Return a low-emphasis text button; keyword arguments override defaults."""
    options = dict(
        text=text,
        command=command,
        fg_color="transparent",
        hover_color="#171D27",
        text_color=MUTED,
        font=font(12),
        height=30,
        corner_radius=8,
        border_width=0,
    )
    options.update(kwargs)
    return ctk.CTkButton(master, **options)


def secondary_button(master, text: str, command, **kwargs) -> ctk.CTkButton:
    """Return a bordered secondary button; keyword arguments override defaults."""
    options = dict(
        text=text,
        command=command,
        fg_color="#171E29",
        hover_color="#1F2836",
        border_width=1,
        border_color=BORDER,
        text_color=TEXT,
        text_color_disabled=DIM,
        font=font(12),
        height=30,
        corner_radius=8,
    )
    options.update(kwargs)
    return ctk.CTkButton(master, **options)


def accent_button(master, text: str, command, **kwargs) -> ctk.CTkButton:
    """Return the primary accent button; keyword arguments override defaults."""
    options = dict(
        text=text,
        command=command,
        fg_color=ACCENT,
        hover_color=ACCENT_HOVER,
        text_color=ACCENT_TEXT,
        text_color_disabled="#84919F",
        font=font(13, "bold"),
        height=40,
        corner_radius=10,
    )
    options.update(kwargs)
    return ctk.CTkButton(master, **options)
