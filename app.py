"""Visor Colour Changer - Titanfall 2 identification colour editor.

The Tk/CustomTkinter UI reads ``Client.dll`` through :mod:`core`, exposes only
the ally, enemy, and neutral colour strings, and delegates privileged writes to
the elevated helper in :mod:`core`. The CLI surface is intentionally small:
``--path`` for an initial DLL and ``--elevated-apply SPEC`` for the helper
process.
"""

from __future__ import annotations

import argparse
import json
import logging
import queue
import re
import sys
import threading
import time
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk
from PIL import Image, ImageTk

import core
from theme import (
    ACCENT,
    AMBER,
    BG,
    BORDER,
    BORDER_SOFT,
    CARD_BG,
    DIM,
    FAINT,
    GREEN,
    MUTED,
    RED,
    SIDEBAR_BG,
    TEXT,
    accent_button,
    font,
    ghost_button,
    middle_ellipsis,
    resource_path,
    secondary_button,
)
from widgets import ALLY_PRESETS, RestoreDialog, TeamCard

log = logging.getLogger("visorcolourchanger.ui")


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

def init_logging() -> None:
    """Configure file logging; fall back to basic logging if the log is unavailable."""
    try:
        core.APP_DIR.mkdir(parents=True, exist_ok=True)
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s %(levelname)s %(name)s: %(message)s",
            handlers=[
                logging.FileHandler(core.LOG_PATH, encoding="utf-8"),
                logging.StreamHandler() if not getattr(sys, "frozen", False) else logging.NullHandler(),
            ],
        )
    except OSError:
        logging.basicConfig(level=logging.INFO)


def load_settings() -> dict:
    """Return saved UI settings, or an empty dict when missing or invalid."""
    try:
        data = json.loads(core.SETTINGS_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_settings(data: dict) -> None:
    """Persist UI settings, logging (but not raising) on a write failure."""
    try:
        core.APP_DIR.mkdir(parents=True, exist_ok=True)
        core.SETTINGS_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except OSError:
        log.exception("Could not write settings")


class App(ctk.CTk):
    """Main window for discovery, editing, backups, and apply/restore flows."""

    def __init__(self, initial_path: str | None = None):
        super().__init__(fg_color=BG)
        self.title("Visor Colour Changer · Titanfall 2")
        self.minsize(1060, 720)
        self._apply_icon()

        self.settings = load_settings()
        self.client: core.ClientFile | None = None
        self.client_path: Path | None = None
        self.baseline: dict[str, tuple[int, int, int]] = {}
        self.editors: dict[str, TeamCard] = {}
        self._backups: list[core.BackupInfo] = []
        self._busy = False
        self._game_running = False
        self._task = "apply"
        self._task_queue: queue.Queue = queue.Queue()
        self._flash_text: str | None = None
        self._flash_colour = GREEN
        self._flash_until = 0.0
        self._default_geometry = False

        self._build_ui()
        self._restore_geometry()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.bind("<Control-Return>", self._on_ctrl_enter)
        self.after(150, lambda: self._startup(initial_path))
        self.after(900, self._poll_game)

    def report_callback_exception(self, exc, value, tb) -> None:
        # Tk otherwise prints callback errors to a hidden console, which can
        # look like the app has frozen. Log them and show a readable message.
        log.error("Unhandled UI callback error", exc_info=(exc, value, tb))
        try:
            messagebox.showerror(
                "Something went wrong",
                str(value),
                parent=self,
            )
        except tk.TclError:
            pass

    # ------------------------------------------------------------------
    # Window chrome
    # ------------------------------------------------------------------
    def _apply_icon(self) -> None:
        icon = resource_path("assets/icon.ico")
        logo = resource_path("assets/logo.png")
        try:
            if icon.is_file():
                self.iconbitmap(str(icon))
        except (tk.TclError, OSError):
            pass
        try:
            if logo.is_file():
                self._icon_photo = ImageTk.PhotoImage(Image.open(logo))
                self.iconphoto(True, self._icon_photo)
        except (tk.TclError, OSError):
            pass

    def _restore_geometry(self) -> None:
        geometry = self.settings.get("geometry")
        match = re.match(r"^(\d+)x(\d+)([+-]\d+[+-]\d+)?$", geometry or "")
        if match and int(match.group(1)) >= 1000 and int(match.group(2)) >= 700:
            try:
                self.geometry(geometry)
                return
            except tk.TclError:
                pass
        self._default_geometry = True
        self.geometry("1180x780")
        self.after(60, self._center_when_ready)

    def _center_when_ready(self, attempt: int = 0) -> None:
        width = self.winfo_width()
        height = self.winfo_height()
        if (width < 400 or height < 300) and attempt < 60:
            # The window is not mapped yet (more likely on a packaged first
            # start); keep checking briefly before positioning it.
            self.after(80, lambda: self._center_when_ready(attempt + 1))
            return
        if self._default_geometry:
            # Apply the design size only after the window is mapped; otherwise
            # the layout can shrink it back to the minimum size on startup.
            self.geometry("1180x780")
            self.update_idletasks()
            width = self.winfo_width()
            height = self.winfo_height()
        if width < 400 or height < 300:
            scale = self._get_window_scaling()
            width = round(1180 * scale)
            height = round(780 * scale)
        x = max(0, (self.winfo_screenwidth() - width) // 2)
        y = max(0, (self.winfo_screenheight() - height) // 3)
        self.geometry(f"+{x}+{y}")

    # ------------------------------------------------------------------
    # Layout
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self._build_sidebar()

        main = ctk.CTkFrame(self, fg_color=BG, corner_radius=0)
        main.grid(row=0, column=1, sticky="nsew")
        main.grid_rowconfigure(1, weight=1)
        main.grid_columnconfigure(0, weight=1)

        self._build_header(main)
        self._build_body(main)
        self._build_footer(main)

    def _build_sidebar(self) -> None:
        sidebar = ctk.CTkFrame(self, width=272, corner_radius=0, fg_color=SIDEBAR_BG)
        sidebar.grid(row=0, column=0, sticky="nsew")
        sidebar.grid_propagate(False)
        sidebar.grid_columnconfigure(0, weight=1)
        sidebar.grid_rowconfigure(6, weight=1)

        brand = ctk.CTkFrame(sidebar, fg_color="transparent")
        brand.grid(row=0, column=0, sticky="ew", padx=20, pady=(22, 16))
        brand.grid_columnconfigure(1, weight=1)
        logo = self._logo_image(34)
        if logo is not None:
            logo_label = ctk.CTkLabel(brand, text="", image=logo)
            logo_label.grid(row=0, column=0, rowspan=2, padx=(0, 11))
        brand_text = ctk.CTkLabel(brand, text="VISOR\nCOLOUR CHANGER",
                                  font=font(14, "bold"), text_color=TEXT,
                                  anchor="w", justify="left")
        brand_text.grid(row=0, column=1, sticky="sw")
        ctk.CTkLabel(brand, text="Titanfall 2", font=font(10), text_color=MUTED,
                     anchor="w").grid(row=1, column=1, sticky="nw", pady=(2, 0))

        divider = ctk.CTkFrame(sidebar, height=1, fg_color=BORDER_SOFT)
        divider.grid(row=1, column=0, sticky="ew", padx=20, pady=(0, 16))

        self._side_heading(sidebar, "GAME FILE").grid(
            row=2, column=0, sticky="w", padx=22, pady=(0, 8))

        game_card = ctk.CTkFrame(sidebar, fg_color=CARD_BG, corner_radius=14,
                                 border_width=1, border_color=BORDER)
        game_card.grid(row=3, column=0, sticky="ew", padx=18)
        game_card.grid_columnconfigure(0, weight=1)
        game_inner = ctk.CTkFrame(game_card, fg_color="transparent")
        game_inner.grid(row=0, column=0, sticky="ew", padx=14, pady=13)
        game_inner.grid_columnconfigure(1, weight=1)

        self.status_dot = ctk.CTkLabel(game_inner, text="●", font=font(12),
                                       text_color=DIM, width=14)
        self.status_dot.grid(row=0, column=0, sticky="nw")
        self.status_title = ctk.CTkLabel(game_inner, text="Looking for Titanfall 2…",
                                         font=font(12, "bold"), text_color=TEXT,
                                         anchor="w", justify="left")
        self.status_title.grid(row=0, column=1, sticky="w")
        self.status_path = ctk.CTkLabel(game_inner, text="", font=font(10),
                                        text_color=DIM, anchor="w", justify="left",
                                        wraplength=190)
        self.status_path.grid(row=1, column=0, columnspan=2, sticky="w", pady=(6, 0))
        self.status_meta = ctk.CTkLabel(game_inner, text="", font=font(9),
                                        text_color=FAINT, anchor="w",
                                        wraplength=190, justify="left")
        self.status_meta.grid(row=2, column=0, columnspan=2, sticky="w", pady=(3, 0))

        buttons = ctk.CTkFrame(game_inner, fg_color="transparent")
        buttons.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(11, 0))
        buttons.grid_columnconfigure(0, weight=1)
        secondary_button(buttons, "Locate game…", self._locate_game, height=28,
                         font=font(11)).grid(row=0, column=0, sticky="ew")
        ghost_button(buttons, "Reload", self._reload_file, height=28,
                     font=font(11), width=58).grid(row=0, column=1, padx=(6, 0))

        self._side_heading(sidebar, "BACKUPS").grid(
            row=4, column=0, sticky="w", padx=22, pady=(18, 8))

        backup_card = ctk.CTkFrame(sidebar, fg_color=CARD_BG, corner_radius=14,
                                   border_width=1, border_color=BORDER)
        backup_card.grid(row=5, column=0, sticky="ew", padx=18)
        backup_card.grid_columnconfigure(0, weight=1)
        backup_inner = ctk.CTkFrame(backup_card, fg_color="transparent")
        backup_inner.grid(row=0, column=0, sticky="ew", padx=14, pady=13)
        backup_inner.grid_columnconfigure(0, weight=1)
        self.backup_label = ctk.CTkLabel(backup_inner, text="No backups yet",
                                         font=font(10), text_color=MUTED,
                                         anchor="w", justify="left", wraplength=190)
        self.backup_label.grid(row=0, column=0, sticky="w")
        backup_buttons = ctk.CTkFrame(backup_inner, fg_color="transparent")
        backup_buttons.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        backup_buttons.grid_columnconfigure((0, 1), weight=1)
        self.backup_btn = secondary_button(backup_buttons, "Back up now",
                                           self._backup_now, height=28, font=font(11))
        self.backup_btn.grid(row=0, column=0, sticky="ew")
        self.restore_btn = secondary_button(backup_buttons, "Restore…",
                                            self._open_restore, height=28,
                                            font=font(11))
        self.restore_btn.grid(row=0, column=1, sticky="ew", padx=(6, 0))
        ghost_button(backup_inner, "Open backups folder →", self._open_backups,
                     font=font(10), height=24).grid(row=2, column=0, sticky="w",
                                                    pady=(6, 0))

        note = ctk.CTkFrame(sidebar, fg_color="#0F141C", corner_radius=12,
                            border_width=1, border_color=BORDER_SOFT)
        note.grid(row=7, column=0, sticky="ew", padx=18, pady=(16, 10))
        note.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(note, text="BEFORE YOU APPLY", font=font(9, "bold"),
                     text_color=FAINT, anchor="w").grid(
            row=0, column=0, sticky="w", padx=13, pady=(11, 3))
        ctk.CTkLabel(
            note,
            text="Close Titanfall 2 first. EA updates can reset Client.dll — "
                 "your backups are kept on this PC.",
            font=font(10), text_color=MUTED, anchor="w", justify="left",
            wraplength=196,
        ).grid(row=1, column=0, sticky="w", padx=13, pady=(0, 11))

        ctk.CTkLabel(sidebar, text="Visor Colour Changer · v2.3", font=font(9),
                     text_color=FAINT).grid(row=8, column=0, pady=(0, 16))

    def _logo_image(self, size: int) -> ctk.CTkImage | None:
        path = resource_path("assets/logo.png")
        if not path.is_file():
            return None
        try:
            image = Image.open(path).convert("RGBA")
        except OSError:
            return None
        return ctk.CTkImage(light_image=image, dark_image=image, size=(size, size))

    def _side_heading(self, master, text: str) -> ctk.CTkLabel:
        return ctk.CTkLabel(master, text=text, font=font(9, "bold"),
                            text_color=DIM, anchor="w")

    def _build_header(self, main) -> None:
        header = ctk.CTkFrame(main, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=30, pady=(24, 8))
        header.grid_columnconfigure(0, weight=1)
        title = ctk.CTkLabel(header, text="Identification colours",
                             font=font(28, "bold"), text_color=TEXT, anchor="w")
        title.grid(row=0, column=0, sticky="w")
        subtitle = ctk.CTkLabel(
            header,
            text="Recolour friendly, hostile, and neutral targets stored in Client.dll.",
            font=font(12), text_color=MUTED, anchor="w")
        subtitle.grid(row=1, column=0, sticky="w", pady=(3, 0))
        actions = ctk.CTkFrame(header, fg_color="transparent")
        actions.grid(row=0, column=1, rowspan=2, sticky="e")
        ghost_button(actions, "How it works", self._how_it_works).pack(side="left")

    def _build_body(self, main) -> None:
        body = ctk.CTkScrollableFrame(
            main, fg_color="transparent", corner_radius=0,
            scrollbar_button_color="#242C3A",
            scrollbar_button_hover_color="#2E3849",
        )
        body.grid(row=1, column=0, sticky="nsew", padx=(18, 6), pady=(4, 0))
        body.grid_columnconfigure((0, 1, 2), weight=1, uniform="team")
        self.body_frame = body
        body.bind("<Configure>", lambda _e: self.after_idle(self._update_scrollbar), add="+")
        body._parent_canvas.bind(
            "<Configure>", lambda _e: self.after_idle(self._update_scrollbar), add="+")

        team_specs = [s for s in core.COLOUR_SPECS if s.group == "team"]
        for column, spec in enumerate(team_specs):
            presets = ALLY_PRESETS if spec.key == "ally" else None
            card = TeamCard(body, spec, spec.default_rgb, self._on_colour_change,
                            presets=presets, lockable=spec.key in ("enemy", "neutral"))
            card.grid(row=0, column=column, sticky="nsew", padx=6, pady=(6, 0))
            self.editors[spec.key] = card

        ctk.CTkFrame(body, height=18, fg_color="transparent").grid(
            row=1, column=0, columnspan=3)

    def _update_scrollbar(self) -> None:
        """Show the body scrollbar only when its content overflows.

        CustomTkinter 6.0 has no automatic mode, so this checks the private
        canvas/scrollbar attributes directly. It is a no-op before the layout
        exists or if those internals are unavailable.
        """
        body = getattr(self, "body_frame", None)
        if body is None:
            return
        canvas = body._parent_canvas
        try:
            region = canvas.cget("scrollregion")
            bottom = float(region.split()[3]) if region else 0.0
        except (ValueError, IndexError, tk.TclError):
            bottom = 0.0
        viewport = canvas.winfo_height()
        if bottom <= viewport + 1:
            body._scrollbar.grid_remove()
        else:
            body._scrollbar.grid()

    def _build_footer(self, main) -> None:
        footer = ctk.CTkFrame(main, fg_color="#0B0E13", corner_radius=0, height=76)
        footer.grid(row=2, column=0, sticky="ew")
        footer.grid_propagate(False)
        line = ctk.CTkFrame(footer, height=1, fg_color=BORDER)
        line.pack(fill="x", side="top")

        inner = ctk.CTkFrame(footer, fg_color="transparent")
        inner.pack(fill="both", expand=True, padx=26, pady=16)
        inner.grid_columnconfigure(0, weight=1)

        status = ctk.CTkFrame(inner, fg_color="transparent")
        status.grid(row=0, column=0, sticky="w")
        self.footer_dot = ctk.CTkLabel(status, text="●", font=font(11),
                                       text_color=DIM, width=16)
        self.footer_dot.pack(side="left")
        self.footer_status = ctk.CTkLabel(status, text="Loading…", font=font(12),
                                          text_color=MUTED, anchor="w")
        self.footer_status.pack(side="left", padx=(2, 0))

        actions = ctk.CTkFrame(inner, fg_color="transparent")
        actions.grid(row=0, column=1, sticky="e")
        self.revert_btn = ghost_button(actions, "Revert", self._revert, width=86,
                                       height=38, font=font(12))
        self.revert_btn.pack(side="left", padx=(0, 10))
        self.apply_btn = accent_button(actions, "Apply to game", self._apply,
                                       width=158)
        self.apply_btn.pack(side="left")

        self.progress = ctk.CTkProgressBar(
            footer, height=2, corner_radius=0, mode="indeterminate",
            progress_color=ACCENT, fg_color="#0B0E13")
        self.progress.set(0)

    # ------------------------------------------------------------------
    # Startup / loading
    # ------------------------------------------------------------------
    def _startup(self, initial_path: str | None) -> None:
        self._refresh_sidebar()
        self._refresh_status()

        candidate = initial_path or self.settings.get("client_path")
        resolved: Path | None = None
        if candidate:
            resolved = core.resolve_client_path(candidate)
        if resolved is None:
            resolved = core.detect_client_dll()
        if resolved is not None:
            self._load(resolved, quiet=True)
        else:
            self._refresh_sidebar()
            self._refresh_status()

    def _load(self, path: str | Path, quiet: bool = False) -> bool:
        try:
            client = core.read_client(path)
        except core.VisorError as exc:
            log.warning("Could not read %s: %s", path, exc)
            self.client = None
            self.client_path = None
            self.baseline = {}
            self.status_dot.configure(text_color=RED)
            self.status_title.configure(text="Game file unavailable")
            self.status_path.configure(text=str(exc).splitlines()[0])
            self.status_meta.configure(text="Use Locate game… to choose Client.dll")
            self._refresh_sidebar()
            self._refresh_status()
            if not quiet:
                messagebox.showerror("Couldn't read file", str(exc).splitlines()[0], parent=self)
            return False

        self.client = client
        self.client_path = client.path
        self.baseline = client.rgb_map()
        for key, rgb in self.baseline.items():
            if key in self.editors:
                self.editors[key].set_rgb(rgb, notify=False)
        self.settings["client_path"] = str(client.path)
        save_settings(self.settings)
        self._refresh_sidebar()
        self._refresh_status()
        if not quiet:
            self._flash("Game file loaded", GREEN)
        return True

    def _location_changed(self) -> None:
        self._refresh_sidebar()
        self._refresh_status()

    def _locate_game(self) -> None:
        initial = str(self.client_path.parent) if self.client_path else str(Path.home())
        selected = filedialog.askopenfilename(
            parent=self,
            title="Locate Titanfall 2",
            initialdir=initial,
            filetypes=[
                ("Titanfall 2", "Titanfall2.exe"),
                ("Game library", "Client.dll"),
                ("All files", "*.*"),
            ],
        )
        if not selected:
            return
        resolved = core.resolve_client_path(selected)
        if resolved is None:
            messagebox.showerror(
                "Game not found",
                "Choose Titanfall2.exe or bin\\x64_retail\\Client.dll.",
                parent=self,
            )
            return
        self._load(resolved, quiet=False)

    def _reload_file(self) -> None:
        if self.client_path is None:
            self._locate_game()
            return
        if self._dirty_keys():
            if not messagebox.askyesno(
                    "Reload file",
                    "Discard unsaved changes?",
                    parent=self):
                return
        self._load(self.client_path, quiet=True)
        self._flash("Reloaded from disk", GREEN)

    # ------------------------------------------------------------------
    # Sidebar / status
    # ------------------------------------------------------------------
    def _refresh_sidebar(self) -> None:
        if self.client is not None and self.client_path is not None:
            self.status_dot.configure(text_color=GREEN)
            self.status_title.configure(text="Titanfall 2 found")
            self.status_path.configure(text=middle_ellipsis(str(self.client_path), 58))
            modified = datetime.fromtimestamp(self.client.mtime_ns / 1e9)
            self.status_meta.configure(
                text=f"{self.client.size / (1024 * 1024):.1f} MB · "
                     f"modified {modified:%b %d, %Y %H:%M}")

        try:
            self._backups = core.list_backups()
        except OSError:
            self._backups = []

        if self._backups:
            latest = self._backups[0]
            count = len(self._backups)
            self.backup_label.configure(
                text=f"Latest: {latest.display}\n"
                     f"{count} backup{'s' if count != 1 else ''} on this PC")
        else:
            self.backup_label.configure(text="No backups yet")

        if self.client is None:
            self.backup_btn.configure(state="disabled")
            self.restore_btn.configure(state="disabled")
            self.status_dot.configure(text_color=RED)
            if self.status_title.cget("text") == "Looking for Titanfall 2…":
                self.status_title.configure(text="Titanfall 2 not found")
                self.status_path.configure(
                    text="Use Locate game… to point at Titanfall2.exe or Client.dll.")
                self.status_meta.configure(text="")
        else:
            self.backup_btn.configure(state="normal")
            self.restore_btn.configure(
                state="normal" if self._backups else "disabled")

    def _refresh_status(self) -> None:
        dirty = len(self._dirty_keys())
        if self._busy:
            text, colour = "Applying changes…", ACCENT
        elif self.client is None:
            text, colour = "No game file loaded", RED
        elif self._flash_text and time.monotonic() < self._flash_until:
            text, colour = self._flash_text, self._flash_colour
        elif self._game_running:
            text, colour = "Titanfall 2 is running — close it to apply", AMBER
        elif dirty:
            text, colour = (f"{dirty} unsaved change{'s' if dirty != 1 else ''}",
                           ACCENT)
        else:
            text, colour = "No unsaved changes", GREEN

        self.footer_status.configure(text=text, text_color=colour)
        self.footer_dot.configure(text_color=colour)

        can_apply = bool(
            dirty and self.client is not None and not self._busy
            and not self._game_running
        )
        state = "normal" if can_apply else "disabled"
        self.apply_btn.configure(state=state)
        self.revert_btn.configure(
            state="normal" if dirty and not self._busy else "disabled")

    def _flash(self, text: str, colour: str = GREEN, seconds: float = 5.0) -> None:
        self._flash_text = text
        self._flash_colour = colour
        self._flash_until = time.monotonic() + seconds
        self._refresh_status()
        self.after(int(seconds * 1000) + 60, self._refresh_status)

    def _poll_game(self) -> None:
        try:
            running = bool(core.running_game_processes())
        except OSError:
            running = False
        if running != self._game_running:
            self._game_running = running
            self._refresh_status()
        self.after(8000, self._poll_game)

    # ------------------------------------------------------------------
    # Editing
    # ------------------------------------------------------------------
    def _dirty_keys(self) -> list[str]:
        if self.client is None:
            return []
        return [key for key, editor in self.editors.items()
                if editor.get_rgb() != self.baseline.get(key)]

    def _on_colour_change(self, _key: str) -> None:
        self._refresh_status()

    def _revert(self) -> None:
        for key, rgb in self.baseline.items():
            if key in self.editors:
                self.editors[key].set_rgb(rgb, notify=False)
        self._flash("Unsaved changes discarded", MUTED, 3.0)

    def _on_ctrl_enter(self, _event) -> str:
        if self.apply_btn.cget("state") == "normal":
            self._apply()
        return "break"

    # ------------------------------------------------------------------
    # Applying
    # ------------------------------------------------------------------
    def _apply(self) -> None:
        if self._busy or self.client is None or self.client_path is None:
            return
        if core.running_game_processes():
            self._game_running = True
            self._refresh_status()
            messagebox.showwarning(
                "Close Titanfall 2 first", "Close the game, then try again.",
                parent=self,
            )
            return
        dirty = self._dirty_keys()
        if not dirty:
            self._flash("No changes to apply", MUTED, 3.0)
            return

        if not messagebox.askyesno(
                "Apply colours", "Apply colours to Client.dll?", parent=self):
            return

        client = self.client
        targets = {key: editor.get_rgb() for key, editor in self.editors.items()}
        self._task = "apply"
        self._set_busy(True)

        def work() -> None:
            try:
                self._task_queue.put(("ok", core.apply_rgb_map(client, targets)))
            except BaseException as exc:  # noqa: BLE001 - reported in the UI
                log.exception("Apply failed")
                self._task_queue.put(("error", exc))

        threading.Thread(target=work, daemon=True).start()
        self._poll_task()

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        if busy:
            self.progress.place(relx=0, rely=1.0, anchor="sw", relwidth=1.0)
            self.progress.lift()
            self.progress.start()
        else:
            self.progress.stop()
            self.progress.place_forget()
        self._refresh_status()

    def _poll_task(self) -> None:
        if not self._busy:
            return
        try:
            kind, payload = self._task_queue.get_nowait()
        except queue.Empty:
            self.after(80, self._poll_task)
            return
        self._set_busy(False)
        task = self._task

        if kind == "error":
            self._refresh_sidebar()
            if isinstance(payload, core.ElevationCancelled):
                self._flash("Administrator permission was cancelled", AMBER)
            elif isinstance(payload, core.VisorError):
                title = ("Couldn't restore Client.dll" if task == "restore"
                         else "Couldn't apply colours")
                messagebox.showerror(title, str(payload), parent=self)
            else:
                messagebox.showerror("Unexpected error", str(payload), parent=self)
            self._refresh_status()
            return

        if task == "apply":
            self._load(self.client_path, quiet=True)
            self._refresh_sidebar()
            self._flash("Colours applied", GREEN, 6.0)
            messagebox.showinfo("Colours applied", "Colours applied.", parent=self)
        else:
            self._load(self.client_path, quiet=True)
            self._refresh_sidebar()
            self._flash("Backup restored", GREEN, 6.0)
            messagebox.showinfo("Backup restored", "Backup restored.", parent=self)

    # ------------------------------------------------------------------
    # Backups
    # ------------------------------------------------------------------
    def _backup_now(self) -> None:
        if self.client_path is None:
            return
        try:
            backup = core.create_backup(self.client_path, "Manual backup")
        except (core.VisorError, OSError) as exc:
            messagebox.showerror("Backup failed", str(exc), parent=self)
            return
        self._refresh_sidebar()
        if backup is not None:
            self._flash(f"Backup saved · {backup.path.name}", GREEN)

    def _open_restore(self) -> None:
        if self.client_path is None:
            return
        backups = core.list_backups()
        if not backups:
            messagebox.showinfo("No backups yet", "No backups yet.", parent=self)
            return
        if core.running_game_processes():
            messagebox.showwarning(
                "Close Titanfall 2 first", "Close the game, then try again.",
                parent=self,
            )
            return
        RestoreDialog(self, backups, self._restore_backup)

    def _restore_backup(self, backup_path: Path) -> None:
        if self.client_path is None:
            return
        if core.running_game_processes():
            self._game_running = True
            self._refresh_status()
            messagebox.showwarning(
                "Close Titanfall 2 first",
                "Restore Client.dll after closing Titanfall 2.",
                parent=self,
            )
            return
        confirm = messagebox.askyesno(
            "Restore backup", f"Restore {backup_path.name}?", parent=self,
        )
        if not confirm:
            return
        # Check again after the confirmation: the game may have started while
        # the dialog was open, which would lock the DLL again.
        if core.running_game_processes():
            messagebox.showwarning(
                "Close Titanfall 2 first", "Close the game, then try again.",
                parent=self,
            )
            return
        dll_path = self.client_path
        self._task = "restore"
        self._set_busy(True)

        def work() -> None:
            try:
                self._task_queue.put(
                    ("ok", core.restore_backup(backup_path, dll_path)))
            except BaseException as exc:  # noqa: BLE001 - reported in the UI
                log.exception("Restore failed")
                self._task_queue.put(("error", exc))

        threading.Thread(target=work, daemon=True).start()
        self._poll_task()

    def _open_backups(self) -> None:
        try:
            core.open_backup_folder()
        except OSError as exc:
            messagebox.showerror("Couldn't open folder", str(exc), parent=self)

    # ------------------------------------------------------------------
    # Misc
    # ------------------------------------------------------------------
    def _how_it_works(self) -> None:
        messagebox.showinfo(
            "How it works",
            "Pick colours, close Titanfall 2, then click Apply.\n"
            "A backup is created automatically. EA updates can reset your colours; "
            "restore a backup from the sidebar.\n\n"
            "Here they come, weapons free",
            parent=self,
        )

    def _on_close(self) -> None:
        if self._busy:
            messagebox.showinfo("Please wait", "Still working...", parent=self)
            return
        if self._dirty_keys():
            if not messagebox.askyesno(
                    "Discard changes?",
                    "Discard unsaved changes?",
                    parent=self):
                return
        try:
            geometry = self.geometry()
            match = re.match(r"^(\d+)x(\d+)([+-]\d+[+-]\d+)?$", geometry or "")
            if match and int(match.group(1)) >= 1000 and int(match.group(2)) >= 700:
                self.settings["geometry"] = geometry
            else:
                self.settings.pop("geometry", None)
            if self.client_path is not None:
                self.settings["client_path"] = str(self.client_path)
            save_settings(self.settings)
        finally:
            self.destroy()


def main() -> int:
    """Start the GUI, or run the elevated helper when --elevated-apply is passed."""
    init_logging()
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--elevated-apply", metavar="SPEC")
    parser.add_argument("--path")
    args, _unknown = parser.parse_known_args()

    if args.elevated_apply:
        return core.run_elevated_spec(args.elevated_apply)

    ctk.set_appearance_mode("dark")
    ctk.set_default_color_theme("dark-blue")
    app = App(initial_path=args.path)
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
