"""Custom widgets for Visor Colour Changer.

The cards share colour-editing behaviour through :class:`ColourEditor`; the
restore dialog is a modal ``CTkToplevel`` that reports the selected backup path
through a callback.
"""

from __future__ import annotations

import os
import tkinter as tk
from pathlib import Path
from tkinter import colorchooser

import customtkinter as ctk
from PIL import Image, ImageDraw, ImageFont, ImageTk

import core
from theme import (
    ACCENT,
    ACCENT_HOVER,
    AMBER,
    BG,
    BORDER,
    BORDER_SOFT,
    CARD_BG,
    CH_B,
    CH_G,
    CH_R,
    DIM,
    FAINT,
    MUTED,
    TEXT,
    accent_button,
    clamp8,
    font,
    ghost_button,
    hex_to_rgb,
    mix,
    rgb_to_hex,
)


# Ally-only dropdown choices: label plus 8-bit RGB. TeamCard appends "Custom"
# when the current colour does not exactly match one of these tuples.
ALLY_PRESETS: list[tuple[str, tuple[int, int, int]]] = [
    ("Blue (Default)", (87, 150, 219)),
    ("Green", (87, 154, 95)),
    ("Purple", (154, 122, 204)),
    ("Pink", (212, 122, 154)),
    ("Orange", (217, 145, 91)),
    ("Red", (204, 91, 91)),
    ("Yellow", (217, 183, 91)),
    ("Cyan", (87, 154, 184)),
]


# --------------------------------------------------------------------------
# Preview swatch
# --------------------------------------------------------------------------

class PreviewSwatch(ctk.CTkFrame):
    """A rounded gradient chip that previews the selected colour."""

    def __init__(self, master, height: int = 84, **kwargs):
        super().__init__(master, fg_color=CARD_BG, corner_radius=12, **kwargs)
        self._logical_height = height
        self._rgb: tuple[int, int, int] = (120, 120, 120)
        self._photo: ImageTk.PhotoImage | None = None
        self._last: tuple[int, int] | None = None
        self._rendered_rgb: tuple[int, int, int] | None = None
        self._dimmed = False
        self._canvas = tk.Canvas(
            self,
            height=self._apply_widget_scaling(height),
            bg=CARD_BG,
            highlightthickness=0,
            bd=0,
        )
        self._canvas.pack(fill="both", expand=True)
        self._canvas.bind("<Configure>", lambda _e: self._render())

    def set_colour(self, rgb: tuple[int, int, int]) -> None:
        rgb = tuple(clamp8(v) for v in rgb)  # type: ignore[assignment]
        if rgb == self._rgb and self._rendered_rgb == rgb:
            return
        self._rgb = rgb  # type: ignore[assignment]
        self._render()

    def set_dimmed(self, dimmed: bool) -> None:
        if self._dimmed == dimmed:
            return
        self._dimmed = dimmed
        self._last = None
        self._render()

    def _render(self) -> None:
        width = int(self._canvas.winfo_width())
        height = int(self._canvas.winfo_height())
        if width < 12 or height < 12:
            return
        if (width, height) == self._last and self._rendered_rgb == self._rgb:
            return
        self._last = (width, height)
        self._rendered_rgb = self._rgb

        rgb = self._rgb
        if self._dimmed:
            rgb = mix(rgb, (26, 30, 38), 0.60)
        bottom = mix(rgb, (9, 12, 17), 0.45)
        strip = Image.new("RGB", (1, height))
        px = strip.load()
        assert px is not None
        for y in range(height):
            t = y / max(1, height - 1)
            px[0, y] = mix(rgb, bottom, t)
        gradient = strip.resize((width, height))

        radius = max(4, int(self._apply_widget_scaling(12)))
        mask = Image.new("L", (width, height), 0)
        ImageDraw.Draw(mask).rounded_rectangle(
            (0, 0, width - 1, height - 1), radius=radius, fill=255)

        canvas_bg = "#0E1218" if self._dimmed else CARD_BG
        image = Image.new("RGB", (width, height), canvas_bg)
        image.paste(gradient, (0, 0), mask)
        ImageDraw.Draw(image).rounded_rectangle(
            (0, 0, width - 1, height - 1),
            radius=radius,
            outline=mix(rgb, (255, 255, 255), 0.10 if self._dimmed else 0.16),
            width=max(1, int(self._apply_widget_scaling(1))),
        )
        self._photo = ImageTk.PhotoImage(image)
        self._canvas.delete("all")
        self._canvas.create_image(0, 0, anchor="nw", image=self._photo)


# --------------------------------------------------------------------------
# Shared colour editor behaviour
# --------------------------------------------------------------------------

class ColourEditor(ctk.CTkFrame):
    """Shared card behaviour for one colour: hex entry, picker, and preview."""

    def __init__(self, master, spec: core.ColourSpec,
                 rgb: tuple[int, int, int], on_change, **kwargs):
        super().__init__(master, fg_color=CARD_BG, corner_radius=14,
                         border_width=1, border_color=BORDER, **kwargs)
        self.spec = spec
        self._rgb: tuple[int, int, int] = tuple(clamp8(v) for v in rgb)  # type: ignore[assignment]
        self._on_change = on_change
        self._suspend = False
        self._valid_hex = rgb_to_hex(self._rgb)
        self.hex_var = tk.StringVar(self, value=self._valid_hex)
        self.hex_entry: ctk.CTkEntry | None = None
        self.picker_btn: ctk.CTkButton | None = None
        self.hex_var.trace_add("write", self._on_hex_write)
        self._build()
        self._apply_visual()

    # -- to override -------------------------------------------------------
    def _build(self) -> None:
        raise NotImplementedError

    def _apply_colour_visual(self) -> None:
        raise NotImplementedError

    # -- public ------------------------------------------------------------
    def get_rgb(self) -> tuple[int, int, int]:
        return self._rgb

    def set_rgb(self, rgb, notify: bool = True) -> None:
        new = tuple(clamp8(v) for v in rgb)
        changed = new != self._rgb
        self._rgb = new  # type: ignore[assignment]
        self._valid_hex = rgb_to_hex(new)
        self._suspend = True
        self.hex_var.set(self._valid_hex)
        self._suspend = False
        self._set_entry_border(True)
        self._apply_visual()
        if notify and changed:
            self._on_change(self.spec.key)

    # -- internals ---------------------------------------------------------
    def _apply_visual(self) -> None:
        self._apply_colour_visual()
        if self.picker_btn is not None:
            self.picker_btn.configure(
                fg_color=self._valid_hex,
                hover_color=rgb_to_hex(mix(self._rgb, (255, 255, 255), 0.24)),
            )

    def _set_entry_border(self, valid: bool) -> None:
        if self.hex_entry is not None:
            self.hex_entry.configure(border_color=BORDER_SOFT if valid else "#A43B45")

    def _on_hex_write(self, *_args) -> None:
        if self._suspend:
            return
        if getattr(self, "_locked", False):
            self._suspend = True
            self.hex_var.set(self._valid_hex)
            self._suspend = False
            self._set_entry_border(True)
            return
        rgb = hex_to_rgb(self.hex_var.get())
        if rgb is None:
            self._set_entry_border(False)
            return
        self._set_entry_border(True)
        if rgb != self._rgb:
            self._rgb = rgb
            self._valid_hex = rgb_to_hex(rgb)
            self._apply_visual()
            self._on_change(self.spec.key)

    def _pick_colour(self) -> None:
        if self._locked:
            return
        result = colorchooser.askcolor(
            color=self._valid_hex,
            parent=self.winfo_toplevel(),
            title=f"{self.spec.label} colour",
        )
        if result and result[0]:
            self.set_rgb(tuple(round(c) for c in result[0]))

    def _reset(self) -> None:
        if self._locked:
            return
        self.set_rgb(self.spec.default_rgb)

    def _hex_row(self, master, *, entry_width: int = 86,
                 button_size: int = 30) -> ctk.CTkFrame:
        row = ctk.CTkFrame(master, fg_color="transparent")
        row.grid_columnconfigure(1, weight=1)
        hash_label = ctk.CTkLabel(row, text="#", font=font(12), text_color=DIM,
                                  width=14)
        hash_label.grid(row=0, column=0, sticky="w")
        self.hex_entry = ctk.CTkEntry(
            row,
            textvariable=self.hex_var,
            width=entry_width,
            height=30,
            corner_radius=8,
            border_width=1,
            border_color=BORDER_SOFT,
            fg_color="#0A0E14",
            text_color=TEXT,
            font=font(12),
            justify="center",
        )
        self.hex_entry.grid(row=0, column=1, sticky="ew", padx=(4, 8))
        self.picker_btn = ctk.CTkButton(
            row,
            text="",
            width=button_size,
            height=button_size,
            corner_radius=button_size // 2,
            fg_color=self._valid_hex,
            hover_color=self._valid_hex,
            border_width=1,
            border_color="#2A3342",
            command=self._pick_colour,
        )
        self.picker_btn.grid(row=0, column=2, sticky="e")
        return row


# --------------------------------------------------------------------------
# Team colour card
# --------------------------------------------------------------------------

def _simple_goat_image() -> Image.Image:
    """Draw a small goat badge when the Windows emoji font is unavailable."""
    scale = 3
    image = Image.new("RGBA", (20 * scale, 20 * scale), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)

    def scaled(value: float) -> int:
        return int(round(value * scale))

    horn = (232, 238, 245, 255)
    face = (214, 222, 232, 255)
    muzzle = (180, 190, 204, 255)
    dark = (40, 48, 60, 255)

    draw.arc((scaled(3), scaled(1), scaled(10), scaled(9)), 180, 360,
             fill=horn, width=scaled(2))
    draw.arc((scaled(10), scaled(1), scaled(17), scaled(9)), 180, 360,
             fill=horn, width=scaled(2))
    draw.polygon([(scaled(5), scaled(8)), (scaled(1), scaled(6)),
                  (scaled(4), scaled(12))], fill=face)
    draw.polygon([(scaled(15), scaled(8)), (scaled(19), scaled(6)),
                  (scaled(16), scaled(12))], fill=face)
    draw.ellipse((scaled(5), scaled(5), scaled(15), scaled(15)), fill=face)
    draw.ellipse((scaled(8), scaled(11), scaled(12), scaled(17)), fill=muzzle)
    draw.ellipse((scaled(8), scaled(9), scaled(9), scaled(10)), fill=dark)
    draw.ellipse((scaled(11), scaled(9), scaled(12), scaled(10)), fill=dark)
    draw.polygon([(scaled(9), scaled(15)), (scaled(11), scaled(15)),
                  (scaled(10), scaled(19))], fill=face)
    return image.resize((56, 56), Image.LANCZOS)


def _goat_image() -> ctk.CTkImage:
    """Render the goat badge, falling back to a simple drawing if needed.

    Tk renders the emoji as a flat glyph, so the detailed version is drawn with
    Pillow's colour font support. Some Windows editions omit that font; the
    fallback keeps the Green preset badge visible without breaking the UI.
    """
    font_path = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / "seguiemj.ttf"
    size = 48
    image = Image.new("RGBA", (size + 8, size + 8), (0, 0, 0, 0))
    try:
        face = ImageFont.truetype(str(font_path), size)
        ImageDraw.Draw(image).text(
            (4, 4), chr(0x1F410), font=face, embedded_color=True)
    except Exception:
        # Decorative only: never let a missing font prevent the cards loading.
        image = _simple_goat_image()
    return ctk.CTkImage(light_image=image, dark_image=image, size=(20, 20))


def _padlock_image(locked: bool, colour: str, scale: int = 3) -> ctk.CTkImage:
    """Draw a crisp closed/open padlock icon (GIMP-style layer lock)."""
    size = 22 * scale
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)

    def scaled(value: float) -> int:
        return int(round(value * scale))

    body = (scaled(4), scaled(10), scaled(18), scaled(18))
    draw.rounded_rectangle(body, radius=scaled(3), fill=colour)

    if locked:
        draw.arc((scaled(6), scaled(2), scaled(16), scaled(13)), 180, 360,
                 fill=colour, width=scaled(2))
        draw.line((scaled(6), scaled(7), scaled(6), scaled(12)),
                  fill=colour, width=scaled(2))
        draw.line((scaled(16), scaled(7), scaled(16), scaled(12)),
                  fill=colour, width=scaled(2))
    else:
        # Shackle shifted up/right with one leg lifted clear of the body.
        draw.arc((scaled(9), scaled(1), scaled(19), scaled(12)), 180, 360,
                 fill=colour, width=scaled(2))
        draw.line((scaled(9), scaled(6), scaled(9), scaled(12)),
                  fill=colour, width=scaled(2))
        draw.line((scaled(19), scaled(6), scaled(19), scaled(4)),
                  fill=colour, width=scaled(2))

    return ctk.CTkImage(light_image=image, dark_image=image, size=(22, 22))


class TeamCard(ColourEditor):
    """A team colour card with slider/number controls, presets, and optional lock."""

    def __init__(self, master, spec: core.ColourSpec,
                 rgb: tuple[int, int, int], on_change,
                 presets: list[tuple[str, tuple[int, int, int]]] | None = None,
                 lockable: bool = False,
                 **kwargs):
        self._presets = presets or []
        self._preset_var: tk.StringVar | None = None
        self._preset_menu: ctk.CTkOptionMenu | None = None
        self._goat_label: ctk.CTkLabel | None = None
        self._lockable = lockable
        self._locked = lockable
        self._lock_btn: ctk.CTkButton | None = None
        self._lock_images: dict[tuple[bool, str], ctk.CTkImage] = {}
        self.reset_btn: ctk.CTkButton | None = None
        super().__init__(master, spec, rgb, on_change, **kwargs)

    def _build(self) -> None:
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.pack(fill="x", padx=16, pady=(14, 8))
        header.grid_columnconfigure(1, weight=1)
        if self._lockable:
            self._lock_btn = ctk.CTkButton(
                header, text="", image=self._lock_photo(self._locked, MUTED),
                width=30, height=30, corner_radius=8,
                fg_color="#151B24", hover_color="#1D2632",
                border_width=1, border_color=BORDER_SOFT,
                command=self._toggle_lock,
            )
            self._lock_btn.grid(row=0, column=0, rowspan=2, sticky="nw", padx=(0, 10))
            name_col, right_col = 1, 2
        else:
            name_col, right_col = 0, 1
        self._name_label = ctk.CTkLabel(header, text=self.spec.label, font=font(16, "bold"),
                                        text_color=TEXT, anchor="w")
        self._name_label.grid(row=0, column=name_col, sticky="w")
        self._blurb_label = ctk.CTkLabel(header, text=self.spec.blurb, font=font(11),
                                         text_color=MUTED, anchor="w")
        self._blurb_label.grid(row=1, column=name_col, sticky="w", pady=(2, 0))
        self.reset_btn = ctk.CTkButton(
            header, text="Reset", width=46, height=24, corner_radius=7,
            fg_color="transparent", hover_color="#1A212C", text_color=DIM,
            font=font(11), command=self._reset,
        )
        self.reset_btn.grid(row=0, column=right_col, rowspan=2, sticky="ne")

        self.preview = PreviewSwatch(self, height=84)
        self.preview.pack(fill="x", padx=16, pady=(4, 12))

        if self._presets:
            preset_row = ctk.CTkFrame(self, fg_color="transparent")
            preset_row.pack(fill="x", padx=16, pady=(0, 8))
            preset_row.grid_columnconfigure(1, weight=1)
            self._preset_label = ctk.CTkLabel(preset_row, text="Preset", font=font(10),
                                              text_color=DIM, anchor="w")
            self._preset_label.grid(row=0, column=0, sticky="w")
            self._preset_var = tk.StringVar(self, value=self._preset_label_for(self._rgb))
            self._preset_menu = ctk.CTkOptionMenu(
                preset_row,
                variable=self._preset_var,
                values=[name for name, _ in self._presets] + ["Custom"],
                command=self._on_preset,
                width=160,
                height=28,
                corner_radius=8,
                font=font(11),
                dropdown_font=font(11),
                fg_color="#171E29",
                button_color="#1D2633",
                button_hover_color="#263041",
                dropdown_fg_color="#11161E",
                dropdown_hover_color="#1A2230",
                dropdown_text_color=TEXT,
                text_color=TEXT,
                anchor="w",
            )
            self._preset_menu.grid(row=0, column=1, sticky="ew", padx=(8, 0))
            self._goat_label = ctk.CTkLabel(
                preset_row, text="", image=_goat_image(), fg_color="transparent")
            self._goat_label.grid(row=0, column=2, padx=(6, 0))
            self._goat_label.grid_remove()

        hex_row = self._hex_row(self)
        hex_row.pack(fill="x", padx=16)

        slider_box = ctk.CTkFrame(self, fg_color="transparent")
        slider_box.pack(fill="x", padx=16, pady=(12, 14))
        slider_box.grid_columnconfigure(1, weight=1)
        self.sliders: list[ctk.CTkSlider] = []
        self.value_vars: list[tk.StringVar] = []
        self.value_entries: list[ctk.CTkEntry] = []
        self._channel_labels: list[ctk.CTkLabel] = []
        self._channel_colours: list[str] = []
        for index, (label, colour) in enumerate(
                (("R", CH_R), ("G", CH_G), ("B", CH_B))):
            text = ctk.CTkLabel(slider_box, text=label, width=12,
                                font=font(10, "bold"), text_color=colour,
                                anchor="w")
            self._channel_colours.append(colour)
            text.grid(row=index, column=0, sticky="w", pady=1)
            slider = ctk.CTkSlider(
                slider_box, from_=0, to=255, number_of_steps=255,
                height=14, corner_radius=7, button_length=14,
                fg_color="#232B38", progress_color=colour,
                button_color="#E9EEF7", button_hover_color="#FFFFFF",
                command=lambda value, i=index: self._on_slider(i, value),
            )
            slider.grid(row=index, column=1, sticky="ew", padx=(6, 8), pady=1)
            var = tk.StringVar(self, value=str(int(self._rgb[index])))
            var.trace_add("write", lambda *_a, i=index: self._on_value_write(i))
            value = ctk.CTkEntry(
                slider_box,
                textvariable=var,
                width=36,
                height=24,
                corner_radius=6,
                border_width=1,
                border_color=BORDER_SOFT,
                fg_color="#0A0E14",
                text_color=MUTED,
                font=font(10),
                justify="center",
            )
            value.grid(row=index, column=2, sticky="e", pady=1)
            value.bind("<Return>", lambda _e, i=index: self._on_value_commit(i))
            value.bind("<FocusOut>", lambda _e, i=index: self._on_value_commit(i))
            self.sliders.append(slider)
            self.value_vars.append(var)
            self.value_entries.append(value)
            self._channel_labels.append(text)

    def _apply_colour_visual(self) -> None:
        self.preview.set_colour(self._rgb)
        self._sync_preset()
        if not hasattr(self, "sliders"):
            return
        for index, slider in enumerate(self.sliders):
            value = int(self._rgb[index])
            if abs(slider.get() - value) > 0.4:
                slider.set(value)
        self._suspend = True
        for index, var in enumerate(self.value_vars):
            var.set(str(int(self._rgb[index])))
        self._suspend = False
        self._apply_lock_state()

    def _on_slider(self, index: int, value: float) -> None:
        if self._locked:
            return
        rgb = list(self._rgb)
        rgb[index] = int(round(value))
        self.set_rgb(tuple(rgb))

    def _preset_label_for(self, rgb: tuple[int, int, int]) -> str:
        for name, preset in self._presets:
            if preset == rgb:
                return name
        return "Custom" if self._presets else ""

    def _on_value_write(self, index: int) -> None:
        if self._suspend or getattr(self, "_locked", False):
            return
        raw = self.value_vars[index].get().strip()
        if not raw:
            return
        try:
            value = clamp8(int(raw))
        except ValueError:
            self.value_entries[index].configure(border_color="#A43B45")
            return
        self.value_entries[index].configure(border_color=BORDER_SOFT)
        rgb = list(self._rgb)
        rgb[index] = value
        if tuple(rgb) == self._rgb:
            return
        self._rgb = tuple(rgb)  # type: ignore[assignment]
        self._valid_hex = rgb_to_hex(self._rgb)
        self._suspend = True
        self.hex_var.set(self._valid_hex)
        for i, var in enumerate(self.value_vars):
            if var.get() != str(int(self._rgb[i])):
                var.set(str(int(self._rgb[i])))
        self._suspend = False
        for i, slider in enumerate(self.sliders):
            if abs(slider.get() - int(self._rgb[i])) > 0.4:
                slider.set(int(self._rgb[i]))
        self.preview.set_colour(self._rgb)
        self._sync_preset()
        self._on_change(self.spec.key)

    def _on_value_commit(self, index: int) -> None:
        if getattr(self, "_locked", False):
            return
        raw = self.value_vars[index].get().strip()
        try:
            value = clamp8(int(raw))
        except ValueError:
            value = int(self._rgb[index])
        self.value_entries[index].configure(border_color=BORDER_SOFT)
        if self.value_vars[index].get() != str(value):
            self.value_vars[index].set(str(value))

    def _sync_preset(self) -> None:
        label = self._preset_label_for(self._rgb)
        if self._preset_var is not None and self._preset_menu is not None:
            self._preset_var.set(label)
        if self._goat_label is not None:
            if label == "Green":
                self._goat_label.grid()
            else:
                self._goat_label.grid_remove()

    def _on_preset(self, choice: str) -> None:
        if self._locked:
            self._sync_preset()
            return
        for name, rgb in self._presets:
            if name == choice:
                self.set_rgb(rgb)
                return

    def _lock_photo(self, locked: bool, colour: str) -> ctk.CTkImage:
        key = (locked, colour)
        if key not in self._lock_images:
            self._lock_images[key] = _padlock_image(locked, colour)
        return self._lock_images[key]

    def _toggle_lock(self) -> None:
        self._locked = not self._locked
        self._apply_lock_state()

    def _apply_lock_state(self) -> None:
        if not hasattr(self, "sliders"):
            return
        locked = self._locked
        state = "disabled" if locked else "normal"

        for slider in self.sliders:
            slider.configure(state=state, button_color="#6B7280" if locked else "#E9EEF7")
        if self.hex_entry is not None:
            self.hex_entry.configure(state=state)
        if self.picker_btn is not None:
            self.picker_btn.configure(state=state)
        if self.reset_btn is not None:
            self.reset_btn.configure(state=state)
        if self._preset_menu is not None:
            self._preset_menu.configure(state=state)

        if self._lock_btn is not None:
            icon_colour = MUTED if locked else ACCENT
            self._lock_btn.configure(
                image=self._lock_photo(locked, icon_colour),
                fg_color="#151B24" if locked else "#162334",
                hover_color="#1D2632" if locked else "#1E3148",
                border_color=BORDER_SOFT if locked else "#35506F",
            )

        # Make the whole card read as disabled when locked.
        self.configure(border_color="#1A202A" if locked else BORDER,
                       fg_color="#0E1218" if locked else CARD_BG)
        if hasattr(self, "_name_label"):
            self._name_label.configure(text_color=FAINT if locked else TEXT)
        if hasattr(self, "_blurb_label"):
            self._blurb_label.configure(text_color="#596273" if locked else MUTED)
        if hasattr(self, "_preset_label"):
            self._preset_label.configure(text_color=FAINT if locked else DIM)
        for label, colour in zip(getattr(self, "_channel_labels", []), getattr(self, "_channel_colours", [])):
            label.configure(text_color=FAINT if locked else colour)
        for entry in getattr(self, "value_entries", []):
            entry.configure(state=state, text_color=FAINT if locked else MUTED,
                            border_color=BORDER_SOFT)
        if hasattr(self, "preview"):
            if hasattr(self.preview, "_canvas"):
                self.preview._canvas.configure(bg="#0E1218" if locked else CARD_BG)
            self.preview.set_dimmed(locked)


# --------------------------------------------------------------------------
# Section header
# --------------------------------------------------------------------------

class SectionHeader(ctk.CTkFrame):
    """Small uppercase section label with an optional right-aligned hint."""

    def __init__(self, master, title: str, hint: str = "", **kwargs):
        super().__init__(master, fg_color="transparent", **kwargs)
        self.grid_columnconfigure(1, weight=1)
        label = ctk.CTkLabel(self, text=title.upper(), font=font(11, "bold"),
                             text_color="#71809A", anchor="w")
        label.grid(row=0, column=0, sticky="w")
        if hint:
            hint_label = ctk.CTkLabel(self, text=hint, font=font(11),
                                      text_color=FAINT, anchor="e")
            hint_label.grid(row=0, column=1, sticky="e")


# --------------------------------------------------------------------------
# Restore dialog
# --------------------------------------------------------------------------

class RestoreDialog(ctk.CTkToplevel):
    """Modal backup picker; ``on_restore`` receives the selected backup path."""

    def __init__(self, master, backups: list[core.BackupInfo], on_restore):
        super().__init__(master, fg_color=BG)
        self.withdraw()
        self.title("Restore Client.dll")
        # Bypass CTkToplevel.resizable(): it schedules another titlebar colour
        # pass that can race with _show_centered and leave this dialog hidden
        # while it still owns the modal grab.
        tk.Toplevel.resizable(self, False, True)
        self.minsize(560, 440)
        self.transient(master)
        self._on_restore = on_restore
        self._rows: dict[str, ctk.CTkFrame] = {}
        self.selected = tk.StringVar(self, value=str(backups[0].path))

        header = ctk.CTkFrame(self, fg_color="transparent")
        header.pack(fill="x", padx=24, pady=(22, 6))
        ctk.CTkLabel(header, text="Restore a backup", font=font(20, "bold"),
                     text_color=TEXT, anchor="w").pack(anchor="w")
        ctk.CTkLabel(
            header,
            text="The current file is backed up first.",
            font=font(11), text_color=MUTED, anchor="w", justify="left",
            wraplength=500,
        ).pack(anchor="w", pady=(4, 0))

        listing = ctk.CTkScrollableFrame(
            self, fg_color="transparent", corner_radius=0,
            scrollbar_button_color="#242C3A",
            scrollbar_button_hover_color="#2E3849",
        )
        listing.pack(fill="both", expand=True, padx=18, pady=(6, 4))

        for backup in backups[:40]:
            self._rows[str(backup.path)] = self._make_row(listing, backup)

        footer = ctk.CTkFrame(self, fg_color="transparent")
        footer.pack(fill="x", padx=24, pady=(8, 22))
        accent_button(footer, "Restore selected", self._restore,
                      width=142, height=36).pack(side="right")
        ghost_button(footer, "Cancel", self._close,
                     width=74, height=36).pack(side="right", padx=(0, 8))

        self.selected.trace_add("write", lambda *_: self._sync_rows())
        self._sync_rows()
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.bind("<Escape>", lambda _e: self._close())
        self.bind("<Return>", lambda _e: self._restore())
        self.after(30, self._show_centered)

    def _make_row(self, master, backup: core.BackupInfo) -> ctk.CTkFrame:
        value = str(backup.path)
        row = ctk.CTkFrame(master, fg_color=CARD_BG, corner_radius=12,
                           border_width=1, border_color=BORDER)
        row.pack(fill="x", padx=4, pady=4)
        row.grid_columnconfigure(1, weight=1)

        radio = ctk.CTkRadioButton(
            row, text="", variable=self.selected, value=value, width=24,
            radiobutton_width=18, radiobutton_height=18,
            border_width_checked=5, border_width_unchecked=2,
            fg_color=ACCENT, hover_color=ACCENT_HOVER, border_color="#3A4658",
        )
        radio.grid(row=0, column=0, rowspan=2, padx=(14, 4), pady=12)

        date_label = ctk.CTkLabel(
            row, text=backup.created.strftime("%b %d, %Y · %H:%M"),
            font=font(12, "bold"), text_color=TEXT, anchor="w")
        date_label.grid(row=0, column=1, sticky="sw", pady=(11, 0))
        reason_label = ctk.CTkLabel(
            row, text=backup.reason, font=font(10), text_color=MUTED,
            anchor="w")
        reason_label.grid(row=1, column=1, sticky="nw", pady=(0, 11))

        meta = f"{backup.size_mb:.1f} MB"
        right = ctk.CTkFrame(row, fg_color="transparent")
        right.grid(row=0, column=2, rowspan=2, padx=(8, 14), pady=11, sticky="e")
        ctk.CTkLabel(right, text=meta, font=font(10), text_color=DIM,
                     anchor="e").pack(anchor="e")
        if backup.is_original:
            ctk.CTkLabel(right, text="ORIGINAL", font=font(9, "bold"),
                         text_color=AMBER, fg_color="#282212",
                         corner_radius=5, height=17, width=58
                         ).pack(anchor="e", pady=(3, 0))

        for widget in (row, date_label, reason_label):
            widget.bind("<Button-1>", lambda _e, v=value: self.selected.set(v))
        return row

    def _sync_rows(self) -> None:
        current = self.selected.get()
        for value, row in self._rows.items():
            row.configure(border_color=ACCENT if value == current else BORDER)

    def _restore(self) -> None:
        path = Path(self.selected.get())
        self._close()
        self._on_restore(path)

    def _close(self) -> None:
        try:
            self.grab_release()
        except tk.TclError:
            pass
        self.destroy()

    def _show_centered(self) -> None:
        if not self.winfo_exists():
            return
        self.update_idletasks()
        width = self.winfo_width()
        height = self.winfo_height()
        master = self.master
        x = master.winfo_rootx() + max(0, (master.winfo_width() - width) // 2)
        y = master.winfo_rooty() + max(0, (master.winfo_height() - height) // 2)
        self.geometry(f"+{x}+{y}")
        self.deiconify()
        self.lift()
        self.focus_force()
        try:
            self.grab_set()
        except tk.TclError:
            pass
