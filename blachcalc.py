import sqlite3
import sys
import tkinter as tk
from copy import deepcopy
from decimal import Decimal, InvalidOperation
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Any, Callable, NamedTuple

from PIL import ImageTk

from app_paths import resource_path
from app_paths import ensure_export_directories
from feedback import FeedbackDialog, add_feedback_tooltip, add_window_feedback_button
from feedback_store import migrate_legacy_feedback
from main_menu import MainMenuView
from material_library import load_materials, material_label
from manual_quote_ui import ManualQuoteDialog
from quote_domain import DEFAULT_OPERATION, OPERATIONS
from exports import (
    OFFICE_FONT_SCALE_DEFAULT_PERCENT,
    OFFICE_FONT_SCALE_MAX_PERCENT,
    OFFICE_FONT_SCALE_MIN_PERCENT,
    OFFICE_ROW_HEIGHT_DEFAULT_MM,
    OFFICE_ROW_HEIGHT_MAX_MM,
    OFFICE_ROW_HEIGHT_MIN_MM,
    PHOTO_WIDTH_DEFAULT_MM,
    PHOTO_WIDTH_MAX_MM,
    PHOTO_WIDTH_MIN_MM,
    office_row_height_mm,
    office_font_scale_percent,
    photo_width_mm,
)
from dashboard_shared import (
    ACCENT,
    ACCENT_DARK,
    BACKGROUND,
    BORDER,
    BRAND_RED,
    INK,
    LOGIN_ENABLED,
    MUTED,
    NAVY_DARK,
    PALE_RED,
    QUOTE_FIELD_COMBO_WIDTH,
    QUOTE_FIELD_ENTRY_WIDTH,
    WHITE,
    parse_ui_scale_percent,
    theme_color,
    theme_color as resolve_theme_color,
    contrasting_text_color,
)
from dashboard_shared import THEME_PALETTE_SETTINGS
from storage import Storage

from dashboard_documents import DashboardDocumentMixin
from dashboard_management import DashboardCustomerMixin
from dashboard_quote import DashboardQuoteMixin

def enable_dpi_awareness() -> None:
    # Bez tego Windows skaluje bitmapowo całe okno, co daje rozmyty obraz na ekranach HiDPI.
    if sys.platform != "win32":
        return
    import ctypes

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except (AttributeError, OSError):
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except (AttributeError, OSError):
            pass


class BlachCalcApp(tk.Tk):
    def __init__(self, storage: Storage) -> None:
        super().__init__()
        self.storage = storage
        self._base_tk_scaling = float(self.tk.call("tk", "scaling"))
        try:
            _user_id, _name = storage.get_desktop_user()
            self.apply_ui_scale(storage.get_settings(_user_id).get("ui_scale_percent"))
        except (sqlite3.Error, OSError, ValueError):
            pass
        self.title("Izo-Technika | BlachCalc — Wyceny CNC")
        screen_width = self.winfo_screenwidth()
        screen_height = self.winfo_screenheight()
        self.geometry(f"{min(1260, screen_width - 40)}x{min(900, screen_height - 80)}")
        self.minsize(min(800, screen_width - 40), min(680, screen_height - 80))
        self._window_mode = "windowed"
        self._window_width = min(1260, screen_width - 40)
        self._window_height = min(900, screen_height - 80)
        self._center_window = True
        self.protocol("WM_DELETE_WINDOW", self.close_application)
        self.configure(bg=BACKGROUND)
        icon_path = resource_path("BlachCalc.ico")
        if icon_path.is_file():
            self.iconbitmap(str(icon_path))
        self.user_id: int | None = None
        self.username = ""
        self._dark_mode = False
        self._theme_settings: dict[str, str] = {}
        self._theme_fade_after_id: str | None = None
        self._simulated_test_stop: Callable[[], None] | None = None
        self._test_demo_armed = False
        self._configure_styles()
        self.bind_all("<Map>", self._theme_mapped_widget, add="+")
        self.bind_all("<Map>", lambda event: add_window_feedback_button(self, event), add="+")
        self.bind_all("<<NotebookTabChanged>>", self._notebook_tab_changed, add="+")
        self.bind_all("<Escape>", self._leave_fullscreen_mode, add="+")
        for shortcut in ("<Control-Shift-e>", "<Control-Shift-E>"):
            self.bind_all(shortcut, self._handle_test_demo_shortcut, add="+")
        if LOGIN_ENABLED:
            self.show_login()
        else:
            user_id, username = self.storage.get_desktop_user()
            settings = self.storage.get_settings(user_id)
            self.set_theme(settings, settings.get("dark_mode") == "1", animate=False)
            self.apply_window_settings(settings)
            self.show_main_menu(user_id, username)

    def apply_ui_scale(self, percent: object) -> None:
        scale = parse_ui_scale_percent(percent)
        self.tk.call("tk", "scaling", self._base_tk_scaling * scale / 100)

    def apply_window_settings(self, settings: dict[str, str]) -> None:
        screen_width = self.winfo_screenwidth()
        screen_height = self.winfo_screenheight()
        try:
            width = int(settings.get("window_width", "1260"))
            height = int(settings.get("window_height", "900"))
        except ValueError as error:
            raise ValueError("Rozmiar okna musi być zapisany jako liczby całkowite.") from error
        minimum_width = min(800, max(1, screen_width - 40))
        minimum_height = min(680, max(1, screen_height - 80))
        if width < minimum_width or height < minimum_height:
            raise ValueError(
                f"Rozmiar okna nie może być mniejszy niż "
                f"{minimum_width} × {minimum_height} pikseli."
            )

        self._window_width = min(width, max(minimum_width, screen_width - 40))
        self._window_height = min(height, max(minimum_height, screen_height - 80))
        self._window_mode = settings.get("window_mode", "windowed")
        self._center_window = settings.get("center_window", "1") != "0"
        if self._window_mode not in {"windowed", "maximized", "fullscreen", "borderless"}:
            raise ValueError("Wybrano nieobsługiwany tryb okna.")

        self.attributes("-fullscreen", False)
        self.overrideredirect(False)
        self.state("normal")
        if self._window_mode == "fullscreen":
            self.attributes("-fullscreen", True)
        elif self._window_mode == "borderless":
            self.overrideredirect(True)
            self.geometry(f"{screen_width}x{screen_height}+0+0")
        elif self._window_mode == "maximized":
            self.state("zoomed")
        else:
            geometry = f"{self._window_width}x{self._window_height}"
            if self._center_window:
                x = max(0, (screen_width - self._window_width) // 2)
                y = max(0, (screen_height - self._window_height) // 2)
                geometry += f"+{x}+{y}"
            self.geometry(geometry)

    def _leave_fullscreen_mode(self, _event: tk.Event) -> str | None:
        if self._window_mode not in {"fullscreen", "borderless"}:
            return None
        self.apply_window_settings({
            "window_mode": "windowed",
            "window_width": str(self._window_width),
            "window_height": str(self._window_height),
            "center_window": "1" if self._center_window else "0",
        })
        return "break"

    def close_application(self) -> None:
        for child in self.winfo_children():
            if isinstance(child, DashboardView) and not child.save_delivery_note_draft():
                return
        self.destroy()

    def _handle_test_demo_shortcut(self, _event: tk.Event) -> str | None:
        stop = getattr(self, "_simulated_test_stop", None)
        if stop is not None:
            stop()
            return "break"
        if not self._test_demo_armed:
            return None
        self._test_demo_armed = False
        for child in self.winfo_children():
            if isinstance(child, DashboardView):
                child.run_application_tests(self, simulated=True)
                return "break"
        return None

    def _configure_styles(self, dark_mode: bool = False) -> None:
        base_theme_color = resolve_theme_color

        def theme_color(value: str, mode: bool) -> str:
            return base_theme_color(value, mode, self._theme_settings)

        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure(".", font=("Segoe UI", 10), foreground=INK)
        style.configure("TFrame", background=BACKGROUND)
        style.configure("Card.TFrame", background=WHITE)
        style.configure("TLabel", background=BACKGROUND, foreground=INK)
        style.configure("Card.TLabel", background=WHITE, foreground=INK)
        style.configure("Muted.TLabel", background=BACKGROUND, foreground=MUTED)
        style.configure("CardMuted.TLabel", background=WHITE, foreground=MUTED)
        style.configure("Title.TLabel", font=("Segoe UI", 25, "bold"), foreground=INK)
        style.configure("Subtitle.TLabel", font=("Segoe UI", 10), foreground=MUTED)
        style.configure("CardTitle.TLabel", background=WHITE, font=("Segoe UI", 12, "bold"))
        style.configure("Total.TLabel", background=WHITE, foreground=ACCENT, font=("Segoe UI", 19, "bold"))
        style.configure(
            "TButton",
            padding=(14, 9),
            background=WHITE,
            foreground=INK,
            borderwidth=1,
            bordercolor=BORDER,
            lightcolor=BORDER,
            darkcolor=BORDER,
            relief="flat",
            font=("Segoe UI", 9, "bold"),
        )
        style.map(
            "TButton",
            background=[("pressed", "#E7EDF5"), ("active", "#F6F8FB"), ("disabled", "#F4F6F8")],
            foreground=[("disabled", "#9AA6B5")],
            bordercolor=[("focus", ACCENT), ("active", "#C7D3E1"), ("!focus", BORDER)],
            lightcolor=[("focus", ACCENT), ("!focus", BORDER)],
            darkcolor=[("focus", ACCENT), ("!focus", BORDER)],
        )
        style.configure(
            "Primary.TButton",
            padding=(16, 9),
            background=ACCENT,
            foreground=WHITE,
            borderwidth=0,
            relief="flat",
            font=("Segoe UI", 10, "bold"),
        )
        style.map(
            "Primary.TButton",
            background=[("pressed", NAVY_DARK), ("active", ACCENT_DARK), ("disabled", "#A7B5C6")],
            foreground=[("disabled", WHITE)],
        )
        style.configure("Danger.TButton", foreground="#B42332", background=WHITE)
        style.map("Danger.TButton", foreground=[("active", "#8F1D29")], background=[("active", "#FFF4F4")])
        style.configure("Quiet.TButton", padding=(9, 6), background=BACKGROUND, foreground=MUTED, borderwidth=0)
        style.map("Quiet.TButton", foreground=[("active", ACCENT)], background=[("active", "#E8EEF5")])
        style.configure(
            "Nav.TButton",
            padding=(13, 10),
            background=WHITE,
            foreground="#42536B",
            borderwidth=0,
            relief="flat",
            anchor="w",
            font=("Segoe UI", 10, "bold"),
        )
        style.map(
            "Nav.TButton",
            background=[("active", "#F1F5F9")],
            foreground=[("active", ACCENT)],
        )
        style.configure(
            "NavActive.TButton",
            padding=(13, 10),
            background="#EAF1F8",
            foreground=ACCENT,
            borderwidth=0,
            relief="flat",
            anchor="w",
            font=("Segoe UI", 10, "bold"),
        )
        style.map("NavActive.TButton", background=[("active", "#E1EAF4")])
        style.configure(
            "TEntry",
            padding=(10, 8),
            fieldbackground=WHITE,
            foreground=INK,
            insertcolor=INK,
            bordercolor=BORDER,
            lightcolor=BORDER,
            darkcolor=BORDER,
            borderwidth=1,
            relief="flat",
        )
        style.map(
            "TEntry",
            fieldbackground=[("readonly", WHITE), ("disabled", "#F4F6F8")],
            foreground=[("readonly", INK), ("disabled", "#64748B")],
            bordercolor=[("focus", ACCENT), ("!focus", BORDER)],
            lightcolor=[("focus", ACCENT), ("!focus", BORDER)],
            darkcolor=[("focus", ACCENT), ("!focus", BORDER)],
        )
        style.configure(
            "TCombobox",
            padding=(10, 7),
            background=WHITE,
            fieldbackground=WHITE,
            foreground=INK,
            bordercolor=BORDER,
            lightcolor=BORDER,
            darkcolor=BORDER,
            borderwidth=1,
            arrowsize=13,
            arrowcolor=MUTED,
        )
        style.configure("ComboboxPopdownFrame", background=WHITE)
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", WHITE), ("disabled", "#F4F6F8")],
            foreground=[("readonly", INK), ("disabled", "#64748B")],
            arrowcolor=[("disabled", "#9AA6B5"), ("pressed", ACCENT_DARK), ("active", ACCENT)],
            bordercolor=[("focus", ACCENT), ("active", "#C7D3E1"), ("!focus", BORDER)],
            lightcolor=[("focus", ACCENT), ("!focus", BORDER)],
            darkcolor=[("focus", ACCENT), ("!focus", BORDER)],
        )
        for base_style in ("TEntry", "TCombobox"):
            style.configure(f"Invalid.{base_style}", fieldbackground=PALE_RED)
            style.map(
                f"Invalid.{base_style}",
                foreground=[("disabled", "#64748B")],
                fieldbackground=[("readonly", PALE_RED), ("!disabled", PALE_RED)],
                bordercolor=[("focus", BRAND_RED), ("!focus", BRAND_RED)],
                lightcolor=[("focus", BRAND_RED), ("!focus", BRAND_RED)],
                darkcolor=[("focus", BRAND_RED), ("!focus", BRAND_RED)],
            )
        style.configure(
            "TRadiobutton",
            background=WHITE,
            foreground=INK,
            padding=(5, 5),
            indicatorsize=15,
            indicatorbackground=WHITE,
            indicatorforeground=ACCENT,
            upperbordercolor=BORDER,
            lowerbordercolor=BORDER,
            font=("Segoe UI", 9),
        )
        style.map(
            "TRadiobutton",
            foreground=[("selected", ACCENT), ("active", INK)],
            indicatorbackground=[("selected", ACCENT), ("active", "#E8EEF5")],
            indicatorforeground=[("selected", WHITE)],
            upperbordercolor=[("focus", ACCENT), ("!focus", BORDER)],
            lowerbordercolor=[("focus", ACCENT), ("!focus", BORDER)],
        )
        style.configure(
            "TCheckbutton",
            background=WHITE,
            foreground=INK,
            padding=(5, 5),
            indicatorsize=16,
            indicatorbackground=WHITE,
            indicatorforeground=ACCENT,
            upperbordercolor=BORDER,
            lowerbordercolor=BORDER,
            font=("Segoe UI", 9),
        )
        style.map(
            "TCheckbutton",
            background=[("active", "#F6F8FB")],
            foreground=[("disabled", "#9AA6B5"), ("active", INK)],
            indicatorbackground=[
                ("disabled", "#F4F6F8"),
                ("selected", ACCENT),
                ("active", "#E8EEF5"),
            ],
            indicatorforeground=[("selected", WHITE)],
            upperbordercolor=[("focus", ACCENT), ("!focus", BORDER)],
            lowerbordercolor=[("focus", ACCENT), ("!focus", BORDER)],
        )
        style.configure(
            "Mode.TRadiobutton",
            background=theme_color("#F4F7FB", dark_mode),
            foreground=INK,
            padding=(10, 7),
            indicatorsize=15,
            indicatorbackground=theme_color("#F4F7FB", dark_mode),
            indicatorforeground=ACCENT,
            font=("Segoe UI", 9, "bold"),
        )
        style.map(
            "Mode.TRadiobutton",
            background=[("active", theme_color("#E8EEF5", dark_mode))],
            foreground=[("selected", ACCENT), ("active", INK)],
            indicatorbackground=[
                ("selected", ACCENT),
                ("active", theme_color("#E8EEF5", dark_mode)),
            ],
            indicatorforeground=[("selected", WHITE)],
        )
        style.configure(
            "Horizontal.TScale",
            background=WHITE,
            troughcolor="#E7EDF5",
            bordercolor=BORDER,
            lightcolor=BORDER,
            darkcolor=BORDER,
            borderwidth=0,
            sliderlength=22,
        )
        style.map(
            "Horizontal.TScale",
            background=[("active", WHITE)],
            troughcolor=[("disabled", "#F4F6F8")],
            bordercolor=[("focus", ACCENT), ("!focus", BORDER)],
        )
        style.configure(
            "Treeview",
            rowheight=36,
            font=("Segoe UI", 9),
            background=WHITE,
            fieldbackground=WHITE,
            foreground=INK,
            borderwidth=0,
            relief="flat",
        )
        style.configure(
            "Treeview.Heading",
            font=("Segoe UI", 9, "bold"),
            background="#EAF0F6",
            foreground="#344B68",
            padding=(10, 10),
            relief="flat",
            borderwidth=0,
        )
        style.map(
            "Treeview.Heading",
            background=[("active", "#DFE8F2")],
            foreground=[("active", INK)],
        )
        style.map(
            "Treeview",
            background=[("selected", "#DCE9F7")],
            foreground=[("selected", INK)],
        )
        for orient, thickness in (("Vertical", 12), ("Horizontal", 12)):
            scrollbar_style = f"{orient}.TScrollbar"
            style.configure(
                scrollbar_style,
                background=WHITE,
                troughcolor="#E7EDF5",
                bordercolor=BORDER,
                lightcolor=BORDER,
                darkcolor=BORDER,
                arrowcolor=MUTED,
                relief="flat",
                width=thickness,
                arrowsize=10,
            )
            style.map(
                scrollbar_style,
                background=[("pressed", WHITE), ("active", WHITE)],
                bordercolor=[("pressed", ACCENT), ("active", ACCENT)],
                arrowcolor=[("active", ACCENT)],
            )
        style.configure(
            "Horizontal.TProgressbar",
            background=ACCENT,
            troughcolor="#E7EDF5",
            bordercolor=BORDER,
            lightcolor=ACCENT,
            darkcolor=ACCENT,
            borderwidth=0,
            thickness=10,
        )
        style.configure("TNotebook", background=BACKGROUND, borderwidth=0, tabmargins=(0, 0, 0, 0))
        style.configure(
            "TNotebook.Tab",
            padding=(20, 12),
            font=("Segoe UI", 9, "bold"),
            background="#E8EDF3",
            foreground=MUTED,
            borderwidth=0,
        )
        style.map(
            "TNotebook.Tab",
            background=[("selected", WHITE), ("active", "#E1E8F0")],
            foreground=[("selected", ACCENT), ("active", INK)],
            expand=[("selected", (0, 0, 0, 2))],
        )
        if self._theme_settings or dark_mode:
            background = theme_color(BACKGROUND, dark_mode)
            surface = theme_color(WHITE, dark_mode)
            text = theme_color(INK, dark_mode)
            muted = theme_color(MUTED, dark_mode)
            accent = theme_color(ACCENT, dark_mode)
            accent_text = contrasting_text_color(accent)
            danger = theme_color("#B42332", dark_mode)
            border = theme_color(BORDER, dark_mode)
            subtle = theme_color("#F4F7FB", dark_mode)
            hover = theme_color("#F6F8FB", dark_mode)
            style.configure(".", foreground=text)
            for name in ("TFrame", "TNotebook"):
                style.configure(name, background=background)
            for name in ("Card.TFrame",):
                style.configure(name, background=surface)
            for name in ("TLabel",):
                style.configure(name, background=background, foreground=text)
            for name in ("Card.TLabel", "CardTitle.TLabel"):
                style.configure(name, background=surface, foreground=text)
            for name in ("Muted.TLabel", "CardMuted.TLabel", "Subtitle.TLabel"):
                style.configure(name, foreground=muted)
            style.configure("Title.TLabel", foreground=text)
            style.configure("Total.TLabel", background=surface, foreground=accent)
            style.configure("TButton", background=surface, foreground=text)
            style.configure(
                "TButton",
                bordercolor=border,
                lightcolor=border,
                darkcolor=border,
            )
            style.map(
                "TButton",
                background=[("pressed", hover), ("active", subtle), ("disabled", background)],
                foreground=[("disabled", muted)],
                bordercolor=[("focus", accent), ("!focus", border)],
                lightcolor=[("focus", accent), ("!focus", border)],
                darkcolor=[("focus", accent), ("!focus", border)],
            )
            style.configure("Primary.TButton", background=accent, foreground=accent_text)
            style.map(
                "Primary.TButton",
                background=[
                    ("pressed", theme_color(NAVY_DARK, dark_mode)),
                    ("active", accent),
                    ("disabled", muted),
                ],
                foreground=[("disabled", contrasting_text_color(muted))],
            )
            style.configure(
                "Danger.TButton",
                background=surface,
                foreground=theme_color("#B42332", dark_mode),
            )
            style.map(
                "Danger.TButton",
                foreground=[("active", theme_color("#8F1D29", dark_mode))],
                background=[("active", theme_color("#FFF4F4", dark_mode))],
            )
            style.configure("Quiet.TButton", background=background, foreground=muted)
            style.map(
                "Quiet.TButton",
                foreground=[("active", text)],
                background=[("active", hover), ("pressed", subtle)],
            )
            style.configure("Nav.TButton", background=surface, foreground=text)
            style.map("Nav.TButton", background=[("active", subtle)], foreground=[("active", accent)])
            style.configure("NavActive.TButton", background=hover, foreground=accent)
            style.map("NavActive.TButton", background=[("active", theme_color("#DCE9F7", dark_mode))])
            for name in ("TEntry", "TCombobox"):
                style.configure(
                    name,
                    fieldbackground=surface,
                    foreground=text,
                    insertcolor=text,
                    bordercolor=border,
                    lightcolor=border,
                    darkcolor=border,
                    background=surface,
                )
                style.configure("ComboboxPopdownFrame", background=surface)
                style.map(
                    name,
                    fieldbackground=[("readonly", surface), ("disabled", background)],
                    foreground=[("readonly", text), ("disabled", muted)],
                    bordercolor=[("focus", accent), ("!focus", border)],
                    lightcolor=[("focus", accent), ("!focus", border)],
                    darkcolor=[("focus", accent), ("!focus", border)],
                )
            style.map(
                "TCombobox",
                arrowcolor=[
                    ("disabled", muted),
                    ("pressed", theme_color(NAVY_DARK, dark_mode)),
                    ("active", accent),
                ],
            )
            for name in ("Invalid.TEntry", "Invalid.TCombobox"):
                style.configure(name, fieldbackground=theme_color("#FFF4F4", dark_mode))
                style.map(
                    name,
                    foreground=[("readonly", text), ("disabled", muted)],
                    fieldbackground=[
                        ("readonly", theme_color("#FFF4F4", dark_mode)),
                        ("!disabled", theme_color("#FFF4F4", dark_mode)),
                    ],
                    bordercolor=[("focus", danger), ("!focus", danger)],
                    lightcolor=[("focus", danger), ("!focus", danger)],
                    darkcolor=[("focus", danger), ("!focus", danger)],
                )
            style.configure("TRadiobutton", background=surface, foreground=text)
            style.configure(
                "TRadiobutton",
                indicatorbackground=surface,
                indicatorforeground=accent,
                upperbordercolor=border,
                lowerbordercolor=border,
            )
            style.map(
                "TRadiobutton",
                foreground=[("selected", accent), ("active", text)],
                indicatorbackground=[("selected", accent), ("active", hover)],
                indicatorforeground=[("selected", accent_text)],
                upperbordercolor=[("focus", accent), ("!focus", border)],
                lowerbordercolor=[("focus", accent), ("!focus", border)],
            )
            style.configure(
                "TCheckbutton",
                background=surface,
                foreground=text,
                indicatorbackground=surface,
                indicatorforeground=accent,
                upperbordercolor=border,
                lowerbordercolor=border,
            )
            style.map(
                "TCheckbutton",
                background=[("active", hover)],
                foreground=[("disabled", muted), ("selected", text), ("active", text)],
                indicatorbackground=[
                    ("disabled", background),
                    ("selected", accent),
                    ("active", hover),
                ],
                indicatorforeground=[("selected", accent_text)],
                upperbordercolor=[("focus", accent), ("!focus", border)],
                lowerbordercolor=[("focus", accent), ("!focus", border)],
            )
            style.configure(
                "Mode.TRadiobutton",
                background=subtle,
                foreground=text,
                indicatorbackground=subtle,
                indicatorforeground=accent,
            )
            style.map(
                "Mode.TRadiobutton",
                background=[("active", hover)],
                foreground=[("selected", accent), ("active", text)],
                indicatorbackground=[("selected", accent), ("active", hover)],
                indicatorforeground=[("selected", accent_text)],
            )
            style.configure(
                "Horizontal.TScale",
                background=surface,
                troughcolor=border,
                bordercolor=border,
                lightcolor=border,
                darkcolor=border,
            )
            style.map(
                "Horizontal.TScale",
                background=[("active", surface)],
                troughcolor=[("disabled", background)],
                bordercolor=[("focus", accent), ("!focus", border)],
            )
            style.configure(
                "Treeview",
                background=surface,
                fieldbackground=surface,
                foreground=text,
            )
            style.map(
                "Treeview",
                background=[("selected", theme_color("#DCE9F7", dark_mode))],
                foreground=[("selected", contrasting_text_color(theme_color("#DCE9F7", dark_mode)))],
            )
            style.configure(
                "Treeview.Heading",
                background=theme_color("#F4F7FB", dark_mode),
                foreground=muted,
            )
            style.map(
                "Treeview.Heading",
                background=[("active", hover)],
                foreground=[("active", text)],
            )
            for orient in ("Vertical", "Horizontal"):
                scrollbar_style = f"{orient}.TScrollbar"
                style.configure(
                    scrollbar_style,
                    background=surface,
                    troughcolor=border,
                    bordercolor=border,
                    lightcolor=border,
                    darkcolor=border,
                    arrowcolor=muted,
                )
                style.map(
                    scrollbar_style,
                    background=[("pressed", surface), ("active", surface)],
                    bordercolor=[("pressed", accent), ("active", accent)],
                    arrowcolor=[("active", accent)],
                )
            style.configure(
                "Horizontal.TProgressbar",
                background=accent,
                troughcolor=border,
                bordercolor=background,
                lightcolor=accent,
                darkcolor=accent,
            )
            style.configure("TNotebook.Tab", background=subtle, foreground=muted)
            style.map(
                "TNotebook.Tab",
                background=[("selected", surface), ("active", hover)],
                foreground=[("selected", accent), ("active", text)],
            )
        self._dark_mode = dark_mode

    def set_theme(
        self,
        settings: dict[str, str],
        dark_mode: bool,
        animate: bool = True,
    ) -> None:
        theme_settings = {
            key: settings.get(key, default)
            for key, (default, _label) in THEME_PALETTE_SETTINGS.items()
        }
        if self._dark_mode == dark_mode and self._theme_settings == theme_settings:
            return
        if self._theme_fade_after_id is not None:
            try:
                self.after_cancel(self._theme_fade_after_id)
            except tk.TclError:
                pass
            self._theme_fade_after_id = None
        self._theme_settings = theme_settings
        self._configure_styles(dark_mode)
        self.configure(bg=theme_color(BACKGROUND, dark_mode, self._theme_settings))

        for child in self.winfo_children():
            self._apply_widget_theme(child, dark_mode)
        if not animate:
            return
        try:
            self.attributes("-alpha", 0.18)
        except tk.TclError:
            return

        steps = 8

        def fade_in(step: int = 1) -> None:
            if not self.winfo_exists():
                return
            try:
                self.attributes("-alpha", min(1.0, 0.18 + 0.82 * step / steps))
            except tk.TclError:
                self._theme_fade_after_id = None
                return
            if step < steps:
                self._theme_fade_after_id = self.after(18, lambda: fade_in(step + 1))
            else:
                self._theme_fade_after_id = None

        self._theme_fade_after_id = self.after(18, fade_in)

    def set_dark_mode(self, dark_mode: bool) -> None:
        self.set_theme(self._theme_settings, dark_mode)

    def _theme_mapped_widget(self, event: tk.Event) -> None:
        widget = event.widget
        if not isinstance(widget, tk.Misc):
            return
        if isinstance(widget, tk.Toplevel) and not getattr(widget, "_blachcalc_faded", False):
            widget._blachcalc_faded = True
            self.fade_window(widget, 0.0, 8)
        self._apply_widget_theme(widget, self._dark_mode)

    def fade_window(self, window: tk.Misc, start: float = 0.82, steps: int = 6) -> None:
        # Krótkie płynne pojawienie się okna; pomijamy okna bez ramki i trwającą animację motywu.
        try:
            if window.overrideredirect() or (
                window is self and self._theme_fade_after_id is not None
            ):
                return
            previous = getattr(window, "_blachcalc_fade_after_id", None)
            if previous is not None:
                window.after_cancel(previous)
            window.attributes("-alpha", start)
        except tk.TclError:
            return

        def step(index: int = 1) -> None:
            try:
                if not window.winfo_exists():
                    return
                window.attributes("-alpha", min(1.0, start + (1.0 - start) * index / steps))
                if index < steps:
                    window._blachcalc_fade_after_id = window.after(16, lambda: step(index + 1))
                else:
                    window._blachcalc_fade_after_id = None
            except tk.TclError:
                pass

        window._blachcalc_fade_after_id = window.after(16, step)

    def _notebook_tab_changed(self, event: tk.Event) -> None:
        if isinstance(event.widget, ttk.Notebook):
            self.fade_window(event.widget.winfo_toplevel(), 0.88, 5)

    def _apply_widget_theme(self, widget: tk.Misc, dark_mode: bool) -> None:
        if getattr(widget, "_blachcalc_skip_theme", False):
            return

        def color(value: str) -> str:
            return theme_color(value, dark_mode, self._theme_settings)

        original_colors = getattr(widget, "_blachcalc_original_colors", {})
        color_options = (
            "background",
            "foreground",
            "highlightbackground",
            "highlightcolor",
            "insertbackground",
            "selectbackground",
            "selectforeground",
            "activebackground",
            "activeforeground",
            "disabledforeground",
        )
        for option in color_options:
            if option not in widget.keys():
                continue
            try:
                value = widget.cget(option)
                if not isinstance(value, str):
                    continue
                original_colors.setdefault(option, value)
                updated = color(original_colors[option])
                if updated != value:
                    widget.configure(**{option: updated})
            except tk.TclError:
                continue
        if original_colors:
            widget._blachcalc_original_colors = original_colors
        if isinstance(widget, ttk.Treeview):
            widget.tag_configure(
                "striped",
                background=color("#F7F9FC"),
            )
        if isinstance(widget, tk.Listbox):
            widget.configure(
                background=color(WHITE),
                foreground=color(INK),
                highlightbackground=color(BORDER),
                highlightcolor=color(ACCENT),
                selectbackground=color("#DCE9F7"),
                selectforeground=contrasting_text_color(color("#DCE9F7")),
            )
        if isinstance(widget, ttk.Combobox):
            popup_listbox = f"{widget}.popdown.f.l"
            if widget.tk.call("winfo", "exists", popup_listbox):
                widget.tk.call(
                    popup_listbox,
                    "configure",
                    "-background",
                    color(WHITE),
                    "-foreground",
                    color(INK),
                    "-highlightbackground",
                    color(BORDER),
                    "-highlightcolor",
                    color(ACCENT),
                    "-selectbackground",
                    color("#DCE9F7"),
                    "-selectforeground",
                    contrasting_text_color(color("#DCE9F7")),
                )
        for child in widget.winfo_children():
            self._apply_widget_theme(child, dark_mode)

    def _clear(self) -> None:
        for child in self.winfo_children():
            child.destroy()

    def show_login(self) -> None:
        self.user_id = None
        self._clear()
        LoginView(self, self.storage).pack(expand=True, fill="both")

    def open_feedback(self, panel: str = "Nieznany", parent: tk.Misc | None = None) -> None:
        FeedbackDialog(self, panel=panel, parent=parent)

    def show_main_menu(self, user_id: int, username: str) -> None:
        self.user_id = user_id
        self.username = username
        self._clear()
        MainMenuView(self, self.storage, user_id, username).pack(fill="both", expand=True)

    def start_application(self) -> None:
        if self.user_id is None:
            self.show_login()
            return
        self.show_dashboard(self.user_id, self.username)

    def show_dashboard(self, user_id: int, username: str) -> None:
        self.user_id = user_id
        self.username = username
        self._clear()
        DashboardView(self, self.storage, user_id, username).pack(fill="both", expand=True)


class LoginView(ttk.Frame):
    def __init__(self, app: BlachCalcApp, storage: Storage) -> None:
        super().__init__(app, padding=24)
        self.app = app
        self.storage = storage
        self.register_mode = False
        self.username_var = tk.StringVar()
        self.password_var = tk.StringVar()
        self.confirm_var = tk.StringVar()

        stage = tk.Frame(self, bg=BACKGROUND)
        stage.place(relx=0.5, rely=0.48, anchor="center")
        tk.Frame(stage, bg=ACCENT, width=6).pack(side="left", fill="y")
        card = tk.Frame(stage, bg=WHITE, padx=42, pady=38, highlightthickness=1, highlightbackground=BORDER)
        card.pack(side="left")
        mark = tk.Frame(card, bg=ACCENT, width=42, height=42)
        mark.pack(anchor="w")
        mark.pack_propagate(False)
        tk.Label(mark, text="B", bg=ACCENT, fg=WHITE, font=("Segoe UI", 22, "bold")).pack(expand=True)
        tk.Label(card, text="BlachCalc", bg=WHITE, fg=INK, font=("Segoe UI", 27, "bold")).pack(anchor="w", pady=(15, 1))
        tk.Label(card, text="KALKULACJE CNC  /  SYSTEM WYCEN", bg=WHITE, fg=MUTED, font=("Segoe UI", 9, "bold")).pack(anchor="w")
        tk.Frame(card, bg=ACCENT, height=3, width=54).pack(anchor="w", pady=(18, 20))
        self.form = tk.Frame(card, bg=WHITE)
        self.form.pack(fill="x")
        self._render_form()
        feedback_button = ttk.Button(
            self,
            text="⚑",
            width=3,
            command=lambda: self.app.open_feedback("Logowanie"),
        )
        feedback_button.place(relx=0.98, rely=0.97, anchor="se")
        add_feedback_tooltip(feedback_button)

    def _render_form(self) -> None:
        for child in self.form.winfo_children():
            child.destroy()
        title = "Utwórz konto" if self.register_mode else "Witaj ponownie"
        subtitle = "Skonfiguruj dostęp do lokalnych wycen." if self.register_mode else "Zaloguj się, aby kontynuować."
        tk.Label(self.form, text=title, bg=WHITE, fg=INK, font=("Segoe UI", 16, "bold")).pack(anchor="w")
        tk.Label(self.form, text=subtitle, bg=WHITE, fg=MUTED, font=("Segoe UI", 9)).pack(anchor="w", pady=(2, 16))
        self._entry_row("Nazwa użytkownika", self.username_var, None)
        self._entry_row("Hasło", self.password_var, "•")
        if self.register_mode:
            self._entry_row("Powtórz hasło", self.confirm_var, "•")
        ttk.Button(
            self.form,
            text="Utwórz konto" if self.register_mode else "Zaloguj się",
            style="Primary.TButton",
            command=self._submit,
        ).pack(fill="x", pady=(9, 8))
        ttk.Button(
            self.form,
            text="Mam już konto" if self.register_mode else "Utwórz konto",
            command=self._toggle_mode,
        ).pack(fill="x")
        tk.Label(
            self.form,
            text="Dane są przechowywane lokalnie na tym komputerze.",
            bg=WHITE,
            fg=MUTED,
            font=("Segoe UI", 8),
        ).pack(anchor="w", pady=(15, 0))

    def _entry_row(self, label: str, variable: tk.StringVar, show: str | None) -> None:
        tk.Label(self.form, text=label, bg=WHITE, fg=INK, font=("Segoe UI", 9, "bold")).pack(anchor="w")
        entry = ttk.Entry(self.form, textvariable=variable, show=show, width=42)
        entry.pack(fill="x", pady=(4, 12), ipady=4)
        if label == "Nazwa użytkownika":
            entry.focus_set()
        if label == "Hasło":
            entry.bind("<Return>", lambda _event: self._submit())

    def _toggle_mode(self) -> None:
        self.register_mode = not self.register_mode
        self.confirm_var.set("")
        self._render_form()

    def _submit(self) -> None:
        username = self.username_var.get()
        password = self.password_var.get()
        try:
            if self.register_mode:
                if password != self.confirm_var.get():
                    raise ValueError("Podane hasła nie są takie same.")
                user_id = self.storage.register(username, password)
                clean_username = username.strip()
            else:
                authenticated = self.storage.authenticate(username, password)
                if authenticated is None:
                    messagebox.showerror("Logowanie", "Nieprawidłowa nazwa użytkownika lub hasło.", parent=self)
                    return
                user_id, clean_username = authenticated
        except ValueError as error:
            messagebox.showerror("Dane konta", str(error), parent=self)
            return
        except sqlite3.Error as error:
            messagebox.showerror("Błąd bazy danych", f"Nie udało się obsłużyć konta:\n{error}", parent=self)
            return
        self.app.show_main_menu(user_id, clean_username)


class SizeSlider(NamedTuple):
    variable: tk.IntVar
    label_var: tk.StringVar
    scale: ttk.Scale

    @property
    def values(self) -> tuple[tk.IntVar, tk.StringVar, ttk.Scale]:
        return tuple(self)


class DashboardView(DashboardQuoteMixin, DashboardCustomerMixin, DashboardDocumentMixin, ttk.Frame):
    def __init__(self, app: BlachCalcApp, storage: Storage, user_id: int, username: str) -> None:
        super().__init__(app, padding=(26, 18))
        self.app = app
        self.storage = storage
        self.user_id = user_id
        self.username = username
        self.settings = storage.get_settings(user_id)
        self.quote_currency = self.settings.get("default_currency", "PLN")
        self.app.set_theme(
            self.settings,
            self.settings.get("dark_mode") == "1",
            animate=False,
        )
        self._cleanup_stale_print_jobs()
        self.draft_items: list[dict[str, Any]] = []
        self.quote_layout_compact = False
        self.editing_draft_index: int | None = None
        self.editing_estimate_id: int | None = None
        self.legacy_pricing_mode = "itemized"
        self.summary_estimate: dict[str, Any] | None = None
        self.delivery_note_estimate_id: int | None = None
        self.delivery_note_initialized = False
        self.delivery_note_return_page = "quote"
        self.delivery_note_rows: list[dict[str, Any]] = []
        self._delivery_note_save_after_id: str | None = None
        self._sidebar_density_after_id: str | None = None
        self._pdf_preview_render_after_id: str | None = None
        self._restoring_delivery_note_draft = False
        self._delivery_note_draft_error_shown = False
        self._pdf_preview_images: list[ImageTk.PhotoImage] = []
        self._pdf_preview_bytes: bytes | None = None
        self._pdf_preview_return_page = "delivery_note"
        self._pdf_preview_print_action: Any = None
        self.logo_image: tk.PhotoImage | None = None
        self.preview_logo_image: tk.PhotoImage | None = None
        self.preview_page_images: list[ImageTk.PhotoImage] = []
        self._quote_history_vars: dict[str, tk.StringVar] = {}
        self._quote_undo_stack: list[dict[str, Any]] = []
        self._quote_redo_stack: list[dict[str, Any]] = []
        self._quote_history_suspended = 0
        self._quote_history_snapshot: dict[str, Any] | None = None
        self.item_photo_data: bytes | None = None
        self.item_photo_name = ""
        self.item_photo_thumbnail: ImageTk.PhotoImage | None = None
        self._global_bindings: list[tuple[str, str]] = []

        self.bind("<Destroy>", self._cancel_pending_estimate_preview, add="+")
        self._build()
        self.refresh_history()
        self.refresh_customers()
        self.after(400, self._maybe_show_welcome)
        self.after(2500, self.check_for_startup_update)

    def _cancel_pending_estimate_preview(self, event: tk.Event) -> None:
        if event.widget is not self:
            return
        for sequence, funcid in self._global_bindings:
            self.app._unbind(("bind", "all", sequence), funcid)
        self._global_bindings.clear()
        for attribute in (
            "_preview_resize_after_id",
            "_delivery_note_save_after_id",
            "_sidebar_density_after_id",
            "_pdf_preview_resize_after_id",
            "_pdf_preview_render_after_id",
        ):
            after_id = getattr(self, attribute, None)
            if after_id is None:
                continue
            try:
                self.after_cancel(after_id)
            except tk.TclError:
                pass
            setattr(self, attribute, None)

    def _build(self) -> None:
        self._page_history: list[str] = []
        self._page_index = -1
        header = tk.Frame(self, bg=WHITE, padx=18, pady=13, highlightthickness=1, highlightbackground=BORDER)
        header.pack(fill="x", pady=(0, 16))
        browse = tk.Frame(header, bg=WHITE)
        browse.pack(side="left", padx=(0, 14))
        self.back_button = ttk.Button(
            browse, text="◀", width=3, style="Quiet.TButton", takefocus=False,
            command=lambda: self._navigate_history(-1),
        )
        self.forward_button = ttk.Button(
            browse, text="▶", width=3, style="Quiet.TButton", takefocus=False,
            command=lambda: self._navigate_history(1),
        )
        self.refresh_button = ttk.Button(
            browse, text="⟳", width=3, style="Quiet.TButton", takefocus=False,
            command=self.refresh_current_page,
        )
        self.home_button = ttk.Button(
            browse, text="⌂", width=3, style="Quiet.TButton", takefocus=False,
            command=lambda: self._show_page("quote"),
        )
        for button in (self.back_button, self.forward_button, self.refresh_button, self.home_button):
            button.pack(side="left", padx=(0, 4))
        self.back_button.configure(state="disabled")
        self.forward_button.configure(state="disabled")
        brand = tk.Frame(header, bg=WHITE)
        brand.pack(side="left", fill="y")
        self.brand_badge = tk.Frame(brand, bg=WHITE)
        self.brand_badge.pack(side="left")
        self._refresh_brand_badge()
        title = tk.Frame(brand, bg=WHITE)
        title.pack(side="left", padx=(11, 0))
        tk.Label(title, text="BlachCalc", bg=WHITE, fg=INK, font=("Segoe UI", 22, "bold")).pack(anchor="w")
        tk.Label(
            title,
            text=f"{self.settings.get('brand_tagline', 'Usługi CNC · Laser · Prasa')}  |  Izo-Technika",
            bg=WHITE,
            fg=MUTED,
            font=("Segoe UI", 9),
        ).pack(anchor="w", pady=(0, 0))
        if LOGIN_ENABLED:
            ttk.Label(header, text=f"Zalogowano: {self.username}", style="Subtitle.TLabel").pack(side="right", padx=(12, 0))
        self.theme_button = ttk.Button(
            header,
            text="☾",
            width=4,
            style="Quiet.TButton",
            command=self.toggle_dark_mode,
        )
        self.theme_button.pack(side="right", padx=(8, 0))
        self._update_theme_button()
        ttk.Button(header, text="⚙  Ustawienia", command=self.open_settings).pack(side="right", padx=(8, 0))
        self.feedback_button = ttk.Button(
            header,
            text="⚑",
            width=3,
            command=self._open_feedback,
        )
        self.feedback_button.pack(side="right", padx=(8, 0))
        add_feedback_tooltip(self.feedback_button)
        self.main_menu_button = ttk.Button(
            header, text="Menu główne", command=self._return_to_main_menu
        )
        self.main_menu_button.pack(side="right", padx=(8, 0))
        exit_action = self.app.show_login if LOGIN_ENABLED else self.app.close_application
        exit_label = "Wyloguj" if LOGIN_ENABLED else "Zamknij"
        ttk.Button(header, text=exit_label, style="Quiet.TButton", command=exit_action).pack(side="right")
        tk.Frame(self, bg=BRAND_RED, height=3).pack(fill="x", pady=(0, 8))

        workspace = tk.Frame(self, bg=BACKGROUND)
        workspace.pack(fill="both", expand=True)
        self.sidebar = tk.Frame(
            workspace,
            bg=WHITE,
            width=320,
            highlightthickness=1,
            highlightbackground=BORDER,
        )
        self.sidebar.pack(side="left", fill="y", padx=(0, 14))
        self.sidebar.pack_propagate(False)
        self.bind("<Configure>", self._resize_workspace, add="+")
        self._build_navigation()
        self.main_content = tk.Frame(workspace, bg=BACKGROUND)
        self.main_content.pack(side="left", fill="both", expand=True)
        self.quote_tab = tk.Frame(self.main_content, bg=BACKGROUND, padx=4, pady=12)
        quote_form_container = tk.Frame(self.quote_tab, bg=BACKGROUND)
        quote_form_container.pack(fill="both", expand=True)
        self.quote_canvas = tk.Canvas(
            quote_form_container,
            bg=BACKGROUND,
            highlightthickness=0,
            borderwidth=0,
        )
        quote_scroll = ttk.Scrollbar(
            quote_form_container,
            orient="vertical",
            command=self.quote_canvas.yview,
        )
        self.quote_canvas.configure(yscrollcommand=quote_scroll.set)
        self.quote_canvas.pack(side="left", fill="both", expand=True)
        quote_scroll.pack(side="right", fill="y")
        self.quote_form = tk.Frame(self.quote_canvas, bg=BACKGROUND)
        self.quote_form_window = self.quote_canvas.create_window(
            (0, 0),
            window=self.quote_form,
            anchor="nw",
        )
        self.quote_form.bind(
            "<Configure>",
            lambda _event: self.quote_canvas.configure(
                scrollregion=self.quote_canvas.bbox("all")
            ),
        )
        self.quote_canvas.bind(
            "<Configure>",
            self._resize_quote_form,
        )
        quote_action_bar = tk.Frame(
            self.quote_tab,
            bg=WHITE,
            padx=18,
            pady=10,
            highlightthickness=1,
            highlightbackground=BORDER,
        )
        quote_action_bar.pack(side="bottom", fill="x", pady=(8, 0))
        tk.Label(
            quote_action_bar,
            text="Wycena zostanie zapisana w lokalnej bazie",
            bg=WHITE,
            fg=MUTED,
            font=("Segoe UI", 9),
        ).pack(side="left", fill="x", expand=True, anchor="w")
        self.save_estimate_button = ttk.Button(
            quote_action_bar,
            text="Zatwierdź wycenę",
            style="Primary.TButton",
            command=self.save_estimate,
        )
        self.save_estimate_button.pack(side="right")
        self.new_estimate_button = ttk.Button(
            quote_action_bar,
            text="＋  Nowa wycena",
            command=self._start_new_estimate,
        )
        self.new_estimate_button.pack(side="right", padx=(0, 8))
        ttk.Button(
            quote_action_bar,
            text="Wycena ręczna",
            command=lambda: ManualQuoteDialog(self),
        ).pack(side="right", padx=(0, 8))
        self.history_tab = tk.Frame(self.main_content, bg=BACKGROUND, padx=4, pady=12)
        self.customers_tab = tk.Frame(self.main_content, bg=BACKGROUND, padx=4, pady=12)
        self.summary_tab = tk.Frame(self.main_content, bg=BACKGROUND, padx=4, pady=12)
        self.delivery_note_tab = tk.Frame(self.main_content, bg=BACKGROUND, padx=4, pady=12)
        self.pdf_preview_tab = tk.Frame(self.main_content, bg=BACKGROUND, padx=4, pady=12)
        self._build_quote_tab()
        self._build_history_tab()
        self._build_customers_tab()
        self._build_summary_tab()
        self._build_delivery_note_tab()
        self._build_pdf_preview_tab()
        self._bind_mousewheel_events(self)
        self._bind_global("<Return>", self._focus_next_entry)
        self._bind_quote_history_shortcuts(self.quote_tab)
        self._bind_quote_history_shortcuts(self.sidebar)
        self._initialize_quote_history()
        self._restore_delivery_note_draft()
        self._bind_global_shortcuts()
        self._show_page("quote")

    def _update_theme_button(self) -> None:
        if not hasattr(self, "theme_button"):
            return
        self.theme_button.configure(
            text="☀" if self.app._dark_mode else "☾",
        )

    def toggle_dark_mode(self) -> None:
        dark_mode = not self.app._dark_mode
        try:
            self.storage.save_settings(
                self.user_id,
                {"dark_mode": "1" if dark_mode else "0"},
            )
        except sqlite3.Error as error:
            messagebox.showerror(
                "Motyw aplikacji",
                f"Nie udało się zapisać ustawienia motywu:\n{error}",
                parent=self,
            )
            return
        self.settings["dark_mode"] = "1" if dark_mode else "0"
        self.app.set_dark_mode(dark_mode)
        self._update_theme_button()

    def _bind_mousewheel_events(self, parent: tk.Widget) -> None:
        self._bind_global("<MouseWheel>", self._on_mousewheel)
        self._bind_global("<Button-4>", self._on_mousewheel_button)
        self._bind_global("<Button-5>", self._on_mousewheel_button)

    def _bind_global(self, sequence: str, handler: Any) -> None:
        funcid = self.bind_all(sequence, handler, add="+")
        if funcid is not None:
            self._global_bindings.append((sequence, funcid))

    def _open_feedback(self) -> None:
        panels = {
            "quote": "Menu wyceny",
            "history": "Historia wycen",
            "customers": "Kartoteka klientów",
            "summary": "Podsumowanie oferty",
            "delivery_note": "Dokument WZ",
            "pdf_preview": "Podgląd dokumentu",
        }
        self.app.open_feedback(panels[self.current_page])

    def _return_to_main_menu(self) -> None:
        if not messagebox.askyesno(
            "Menu główne",
            "Wrócić do menu głównego? Niezapisane dane wyceny zostaną utracone.",
            parent=self,
        ):
            return
        if self.save_delivery_note_draft():
            self.app.show_main_menu(self.user_id, self.username)

    def _build_navigation(self) -> None:
        navigation = tk.Frame(self.sidebar, bg=WHITE, padx=14, pady=16)
        navigation.pack(fill="x")
        tk.Label(
            navigation,
            text="NAWIGACJA",
            bg=WHITE,
            fg=MUTED,
            font=("Segoe UI", 8, "bold"),
        ).pack(anchor="w", padx=(10, 0), pady=(0, 8))
        self.navigation_buttons: dict[str, ttk.Button] = {}
        for key, label in (
            ("quote", "＋   Nowa wycena"),
            ("history", "▤   Historia wycen"),
            ("customers", "♙   Kartoteka klientów"),
            ("summary", "▧   Podsumowanie oferty"),
        ):
            button = ttk.Button(
                navigation,
                text=label,
                style="Nav.TButton",
                command=(
                    self._start_new_estimate
                    if key == "quote"
                    else lambda page=key: self._show_page(page)
                ),
            )
            button.pack(fill="x", pady=2)
            self.navigation_buttons[key] = button
            if key == "summary":
                button.configure(state="disabled")
        self.delivery_note_navigation_button = ttk.Button(
            navigation,
            text="▣   Generuj WZ",
            style="Nav.TButton",
            command=self._open_delivery_note_from_navigation,
        )
        self.delivery_note_navigation_button.pack(fill="x", pady=2)
        self.navigation_buttons["delivery_note"] = self.delivery_note_navigation_button
        tk.Frame(self.sidebar, bg=BORDER, height=1).pack(fill="x", padx=14)
        self.sidebar_order_block = tk.Frame(self.sidebar, bg=WHITE)
        self.sidebar_order_block.pack(fill="x")
        tk.Label(
            self.sidebar_order_block,
            text="BIEŻĄCE ZAMÓWIENIE",
            bg=WHITE,
            fg=INK,
            font=("Segoe UI", 9, "bold"),
        ).pack(anchor="w", padx=24, pady=(15, 8))
        self.sidebar_order_var = tk.StringVar(value="Zleceniodawca: —\nNr zamówienia: —")
        self.sidebar_order_label = tk.Label(
            self.sidebar_order_block,
            textvariable=self.sidebar_order_var,
            bg=WHITE,
            fg=MUTED,
            font=("Segoe UI", 9),
            justify="left",
            anchor="w",
            wraplength=280,
        )
        self.sidebar_order_label.pack(fill="x", padx=24, pady=(0, 10))

    def _page_available(self, page: str) -> bool:
        if page == "summary":
            return self.summary_estimate is not None
        if page == "delivery_note":
            return self.delivery_note_initialized
        return True

    def _show_page(self, page: str, record: bool = True) -> None:
        pages = {
            "quote": self.quote_tab,
            "history": self.history_tab,
            "customers": self.customers_tab,
            "summary": self.summary_tab,
            "delivery_note": self.delivery_note_tab,
            "pdf_preview": self.pdf_preview_tab,
        }
        if not self._page_available(page):
            return
        selected = pages[page]
        page_changed = getattr(self, "current_page", None) != page
        for frame in pages.values():
            frame.pack_forget()
        selected.pack(fill="both", expand=True)
        if page_changed:
            self.app.fade_window(self.app)
        self.current_page = page
        if record and (self._page_index < 0 or self._page_history[self._page_index] != page):
            del self._page_history[self._page_index + 1:]
            self._page_history.append(page)
            self._page_index = len(self._page_history) - 1
        self._update_history_buttons()
        if page == "pdf_preview":
            if self._pdf_preview_render_after_id is not None:
                self.after_cancel(self._pdf_preview_render_after_id)
            self._pdf_preview_render_after_id = self.after_idle(
                self._render_document_preview
            )
        for key, button in self.navigation_buttons.items():
            active_page = "delivery_note" if page == "pdf_preview" else page
            button.configure(style="NavActive.TButton" if key == active_page else "Nav.TButton")

    def _history_target(self, step: int) -> int | None:
        index = self._page_index + step
        while 0 <= index < len(self._page_history):
            if self._page_available(self._page_history[index]):
                return index
            index += step
        return None

    def _update_history_buttons(self) -> None:
        for button, step in ((self.back_button, -1), (self.forward_button, 1)):
            button.configure(state="normal" if self._history_target(step) is not None else "disabled")

    def _navigate_history(self, step: int) -> None:
        index = self._history_target(step)
        if index is None:
            return
        self._page_index = index
        self._show_page(self._page_history[index], record=False)

    def refresh_current_page(self) -> None:
        self.refresh_history()
        self.refresh_customers()
        if self.current_page == "pdf_preview":
            self._render_document_preview()

    def _bind_global_shortcuts(self) -> None:
        shortcuts = (
            (("<Alt-Left>",), lambda: self._navigate_history(-1)),
            (("<Alt-Right>",), lambda: self._navigate_history(1)),
            (("<F5>",), self.refresh_current_page),
            (("<Control-s>", "<Control-S>"), self._shortcut_save),
            (("<Control-n>", "<Control-N>"), self._shortcut_new),
            (("<Control-p>", "<Control-P>"), self._shortcut_print),
            (("<Control-Shift-D>",), self._shortcut_duplicate),
            (("<Control-Key-1>",), lambda: self._show_page("quote")),
            (("<Control-Key-2>",), lambda: self._show_page("history")),
            (("<Control-Key-3>",), lambda: self._show_page("customers")),
            (("<Control-Key-4>",), lambda: self._show_page("summary")),
        )
        for sequences, handler in shortcuts:
            for sequence in sequences:
                self._bind_global(sequence, lambda event, action=handler: self._run_shortcut(event, action))
        self._bind_global("<F1>", lambda event: self._run_shortcut(event, self._show_shortcuts_help))

    def _run_shortcut(self, event: tk.Event, action: Any) -> str | None:
        try:
            if event.widget.winfo_toplevel() is not self.winfo_toplevel():
                return None
        except (AttributeError, tk.TclError):
            return None
        action()
        return "break"

    def _shortcut_save(self) -> None:
        page = getattr(self, "current_page", "quote")
        if page == "quote":
            self.save_estimate()
        elif page == "summary":
            self.export_summary_pdf()
        elif page == "delivery_note":
            self.save_delivery_note_draft()
        elif page == "pdf_preview":
            self._save_current_document_preview()

    def _shortcut_new(self) -> None:
        self._start_new_estimate()

    def _start_new_estimate(self) -> None:
        has_unsaved_data = bool(
            self.draft_items
            or self.customer_var.get().strip()
            or self.order_number_var.get().strip()
            or self.notes_var.get().strip()
            or any(
                self.item_vars[key].get().strip()
                for key in (
                    "element_name",
                    "material",
                    "thickness_mm",
                    "used_weight_kg",
                    "used_area_m2",
                    "dimension_1",
                    "dimension_2",
                    "hole_diameters",
                )
            )
        )
        if has_unsaved_data and not messagebox.askyesno(
            "Nowa wycena",
            "Rozpocząć nową wycenę? Niezapisane dane i pozycje zostaną usunięte.",
            parent=self,
        ):
            return
        self.clear_form()
        self.quote_currency = self.settings.get("default_currency", "PLN")
        self._update_currency_labels()
        self._show_page("quote")

    def _shortcut_print(self) -> None:
        page = getattr(self, "current_page", "quote")
        if page == "summary":
            self.print_summary_pdf()
        elif page == "pdf_preview":
            self._print_current_document_preview()
        elif page == "delivery_note":
            self.print_delivery_note()
        elif page == "history":
            self.export_pdf()

    def _shortcut_duplicate(self) -> None:
        page = getattr(self, "current_page", "quote")
        if page == "summary":
            self.copy_summary_estimate()
        elif page == "history":
            self.copy_selected_estimate()

    def _show_shortcuts_help(self) -> None:
        messagebox.showinfo(
            "Skróty klawiszowe",
            "Ctrl+N — nowe zamówienie\n"
            "Ctrl+P — drukuj ofertę lub WZ / eksport PDF (historia)\n"
            "Ctrl+S — zapisz wycenę, PDF z podglądu albo szkic WZ\n"
            "Ctrl+Shift+D — kopiuj wycenę do nowej (podsumowanie / historia)\n"
            "Ctrl+Z / Ctrl+X — cofnij / ponów zmianę w formularzu\n"
            "Ctrl+1…4 — Wycena, Historia, Klienci, Podsumowanie\n"
            "F1 — ta pomoc",
            parent=self,
        )

    def _on_mousewheel(self, event: tk.Event) -> str | None:
        steps = -int(event.delta / 120)
        if steps == 0 and event.delta:
            steps = -1 if event.delta > 0 else 1
        return self._scroll_at_pointer(
            event,
            steps,
            horizontal=bool(event.state & 0x0001),
        )

    def _on_mousewheel_button(self, event: tk.Event) -> str | None:
        return self._scroll_at_pointer(event, -1 if event.num == 4 else 1)

    def _scroll_at_pointer(
        self,
        event: tk.Event,
        steps: int,
        horizontal: bool = False,
    ) -> str | None:
        if not steps:
            return None
        try:
            widget = self.winfo_containing(event.x_root, event.y_root)
        except (KeyError, tk.TclError):
            widget = None
        if widget is None:
            return None
        numeric_result = self._adjust_numeric_field(widget, -steps)
        if numeric_result is not None:
            return numeric_result
        scrollable_types = (tk.Canvas, tk.Listbox, tk.Text, ttk.Treeview)
        draft_card = getattr(self, "draft_card", None)
        while widget is not None and widget is not self:
            if isinstance(widget, ttk.Scrollbar):
                command = widget.tk.splitlist(widget.cget("command"))
                if command:
                    widget.tk.call(
                        *command,
                        "scroll",
                        steps,
                        "units",
                    )
                    return "break"
            if isinstance(widget, scrollable_types):
                view_method = "xview" if horizontal else "yview"
                if hasattr(widget, view_method):
                    view = getattr(widget, view_method)()
                    can_scroll = (
                        view[1] < 1 if steps > 0 else view[0] > 0
                    ) if len(view) == 2 else False
                    if can_scroll:
                        getattr(widget, f"{view_method}_scroll")(steps, "units")
                        return "break"
            if widget is draft_card:
                view = self.draft_tree.yview()
                can_scroll = (
                    view[1] < 1 if steps > 0 else view[0] > 0
                ) if len(view) == 2 else False
                if can_scroll:
                    self.draft_tree.yview_scroll(steps, "units")
                    return "break"
            widget = widget.master
        return None

    @staticmethod
    def _adjust_numeric_field(widget: tk.Widget, increment: int) -> str | None:
        if not isinstance(widget, (tk.Entry, ttk.Entry, tk.Spinbox, ttk.Spinbox)):
            return None
        try:
            if str(widget.cget("state")) in {"disabled", "readonly"}:
                return None
            raw_value = widget.get().strip()
        except (AttributeError, tk.TclError):
            return None
        if not raw_value:
            return None
        try:
            value = Decimal(raw_value.replace(",", "."))
        except InvalidOperation:
            return None
        if not value.is_finite():
            return None
        exponent = value.as_tuple().exponent
        step = Decimal(1).scaleb(min(exponent, 0))
        minimum = getattr(widget, "_wheel_minimum", Decimal("0"))
        maximum = getattr(widget, "_wheel_maximum", None)
        if maximum is not None:
            span = maximum - minimum + step
            offset = (value + step * increment - minimum) % span
            next_value = minimum + (offset + span) % span
        else:
            next_value = max(minimum, value + step * increment)
        text = format(next_value, "f")
        if "," in raw_value:
            text = text.replace(".", ",")
        try:
            widget.delete(0, "end")
            widget.insert(0, text)
        except tk.TclError:
            return None
        return "break"

    def _focus_chain_step(self, event: tk.Event, step: int, submit_at_end: bool = False) -> str | None:
        chain = getattr(self, "_item_focus_chain", [])
        if event.widget not in chain:
            return None
        index = chain.index(event.widget) + step
        while 0 <= index < len(chain) and (
            str(chain[index].cget("state")) == "disabled"
            or (chain[index] is self.material_price_entry and str(chain[index].cget("state")) == "readonly")
            or not chain[index].winfo_ismapped()
        ):
            index += step
        if 0 <= index < len(chain):
            target = chain[index]
            target.focus_set()
            if isinstance(target, (ttk.Entry, tk.Entry)):
                target.selection_range(0, "end")
        elif submit_at_end and step > 0:
            self.add_item()
        return "break"

    def _refresh_material_choices(self) -> None:
        self.material_records = load_materials(
            self.settings.get("materials_library"),
            self.settings.get("materials", ""),
        )
        name_counts: dict[str, int] = {}
        for material in self.material_records:
            name_counts[material["name"].casefold()] = (
                name_counts.get(material["name"].casefold(), 0) + 1
            )
        self._material_choice_records = {}
        for material in self.material_records:
            label = material_label(material)
            if name_counts[material["name"].casefold()] > 1:
                label = f"{material['category']} · {label}"
            self._material_choice_records[label] = material
        self.material_combo.configure(
            values=tuple(self._material_choice_records),
            state="readonly" if self._material_choice_records else "normal",
        )

    def _select_library_material(self, _event: tk.Event | None = None) -> None:
        material = self._material_choice_records.get(self.item_vars["material"].get())
        if material is None:
            return
        self.item_vars["material"].set(material["name"])
        self.item_vars["thickness_mm"].set(material["thickness_mm"])
        if material["price_per_kg"]:
            self.item_vars["price_per_kg"].set(material["price_per_kg"])

    def _update_currency_labels(self) -> None:
        currency = getattr(self, "quote_currency", "PLN")
        if hasattr(self, "price_per_kg_label"):
            unit = "m²" if self.item_vars["material_basis"].get() == "m2" else "kg"
            self.price_per_kg_label.configure(text=f"Cena materiału ({currency}/{unit})")
        if hasattr(self, "burning_rate_label"):
            self.burning_rate_label.configure(text=f"Stawka palenia ({currency}/godz.)")

    def _focus_next_entry(self, event: tk.Event) -> str | None:
        editable_types = (tk.Entry, tk.Spinbox, ttk.Entry, ttk.Combobox, ttk.Spinbox)
        if not isinstance(event.widget, editable_types):
            return None
        if event.widget in getattr(self, "_item_focus_chain", []):
            return self._focus_chain_step(event, 1, submit_at_end=True)
        current = event.widget
        candidate = current.tk_focusNext()
        while candidate is not current:
            if isinstance(candidate, editable_types):
                candidate.focus_set()
                break
            candidate = candidate.tk_focusNext()
        return "break"

    def _register_validation_fields(self) -> None:
        def first_entry(widget: tk.Widget) -> tk.Widget | None:
            if isinstance(widget, (ttk.Entry, ttk.Combobox)):
                return widget
            for child in widget.winfo_children():
                found = first_entry(child)
                if found is not None:
                    return found
            return None

        cells: dict[str, tk.Widget] = {
            **self.item_field_cells,
            "quantity": self.quantity_cell,
            "hours": self.time_cell,
        }
        self._field_widgets: dict[str, tk.Widget] = {}
        for field, cell in cells.items():
            entry = first_entry(cell)
            if entry is not None:
                self._field_widgets[field] = entry
        self._field_widgets["customer"] = self.customer_combo
        self._field_widgets["order_number"] = self.order_number_entry
        aliases = {
            "minutes": "hours",
            "seconds": "hours",
            "dimension_1": "dimensions",
            "dimension_2": "dimensions",
        }
        variables = {**self.item_vars, "customer": self.customer_var, "order_number": self.order_number_var}
        for name, variable in variables.items():
            variable.trace_add(
                "write",
                lambda *_args, field=aliases.get(name, name): self._clear_invalid(field),
            )

    def _mark_invalid(self, field: str | None) -> None:
        widget = self._field_widgets.get(field) if field else None
        if widget is None:
            return
        base_style = "TCombobox" if isinstance(widget, ttk.Combobox) else "TEntry"
        widget.configure(style=f"Invalid.{base_style}")
        self._scroll_quote_form_to(widget)
        widget.focus_set()

    def _clear_invalid(self, field: str) -> None:
        widget = getattr(self, "_field_widgets", {}).get(field)
        if widget is not None:
            widget.configure(style="TCombobox" if isinstance(widget, ttk.Combobox) else "TEntry")

    def _clear_all_invalid(self) -> None:
        for field in getattr(self, "_field_widgets", {}):
            self._clear_invalid(field)

    def _scroll_quote_form_to(self, widget: tk.Widget) -> None:
        self.update_idletasks()
        form_height = max(1, self.quote_form.winfo_height())
        offset = widget.winfo_rooty() - self.quote_form.winfo_rooty()
        visible_top = self.quote_canvas.canvasy(0)
        visible_bottom = visible_top + self.quote_canvas.winfo_height()
        if offset < visible_top + 10 or offset + widget.winfo_height() > visible_bottom - 10:
            self.quote_canvas.yview_moveto(max(0.0, (offset - 60) / form_height))

    def _show_validation_error(self, title: str, error: ValueError) -> None:
        self._clear_all_invalid()
        self._mark_invalid(getattr(error, "field", None))
        messagebox.showerror(title, str(error), parent=self)
        field = getattr(error, "field", None)
        widget = self._field_widgets.get(field) if field else None
        if widget is not None:
            widget.focus_set()

    def _initialize_quote_history(self) -> None:
        self._register_validation_fields()
        self._quote_history_vars = {
            "customer": self.customer_var,
            "order_number": self.order_number_var,
            "notes": self.notes_var,
            **self.item_vars,
        }
        for variable in self._quote_history_vars.values():
            variable.trace_add("write", self._quote_form_changed)
        self._quote_history_snapshot = self._capture_quote_state()

    def _bind_quote_history_shortcuts(self, widget: tk.Widget) -> None:
        widget.bind("<Control-z>", self._undo_quote_change, add="+")
        widget.bind("<Control-x>", self._redo_quote_change, add="+")
        for child in widget.winfo_children():
            self._bind_quote_history_shortcuts(child)

    def _capture_quote_state(self) -> dict[str, Any]:
        return {
            "variables": {
                name: variable.get()
                for name, variable in self._quote_history_vars.items()
            },
            "draft_items": deepcopy(self.draft_items),
            "calculation_mode": self.calculation_mode_var.get(),
            "operation": self.operation_var.get(),
            "editing_draft_index": self.editing_draft_index,
            "editing_estimate_id": self.editing_estimate_id,
            "legacy_pricing_mode": self.legacy_pricing_mode,
            "item_photo_data": self.item_photo_data,
            "item_photo_name": self.item_photo_name,
        }

    def _quote_form_changed(self, *_args: object) -> None:
        if self._quote_history_suspended or self._quote_history_snapshot is None:
            return
        current = self._capture_quote_state()
        if current == self._quote_history_snapshot:
            return
        self._quote_undo_stack.append(self._quote_history_snapshot)
        del self._quote_undo_stack[:-100]
        self._quote_redo_stack.clear()
        self._quote_history_snapshot = current

    def _begin_quote_change(self) -> None:
        if self._quote_history_suspended == 0 and self._quote_history_snapshot is not None:
            current = self._capture_quote_state()
            if current != self._quote_history_snapshot:
                self._quote_undo_stack.append(self._quote_history_snapshot)
            else:
                self._quote_undo_stack.append(current)
            del self._quote_undo_stack[:-100]
            self._quote_redo_stack.clear()
        self._quote_history_suspended += 1

    def _end_quote_change(self) -> None:
        self._quote_history_suspended = max(0, self._quote_history_suspended - 1)
        if self._quote_history_suspended == 0:
            self._quote_history_snapshot = self._capture_quote_state()

    def _undo_quote_change(self, _event: tk.Event | None = None) -> str | None:
        if not self.quote_tab.winfo_ismapped():
            return None
        if self._quote_undo_stack:
            self._quote_redo_stack.append(self._capture_quote_state())
            self._restore_quote_state(self._quote_undo_stack.pop())
        return "break"

    def _redo_quote_change(self, _event: tk.Event | None = None) -> str | None:
        if not self.quote_tab.winfo_ismapped():
            return None
        if self._quote_redo_stack:
            self._quote_undo_stack.append(self._capture_quote_state())
            self._restore_quote_state(self._quote_redo_stack.pop())
        return "break"

    def _restore_quote_state(self, state: dict[str, Any]) -> None:
        self._quote_history_suspended += 1
        try:
            for name, value in state["variables"].items():
                self._quote_history_vars[name].set(value)
            self.draft_items = deepcopy(state["draft_items"])
            self.calculation_mode_var.set(state["calculation_mode"])
            self.operation_var.set(state.get("operation", OPERATIONS[DEFAULT_OPERATION]))
            self.editing_draft_index = state["editing_draft_index"]
            self.editing_estimate_id = state["editing_estimate_id"]
            self.legacy_pricing_mode = state["legacy_pricing_mode"]
            self._set_item_photo(state["item_photo_data"], state["item_photo_name"])
            self._update_calculation_form()
            if self.editing_draft_index is None:
                self.add_item_button.configure(text="＋  Dodaj partię" if state["calculation_mode"] == "whole_order" else "＋  Dodaj do pełnej partii" if state["calculation_mode"] == "full_batch" else "＋  Dodaj pozycję")
                self.cancel_item_edit_button.pack_forget()
            else:
                self.add_item_button.configure(text="Zapisz zmiany pozycji")
                self.add_edited_item_button.pack(side="right", padx=(0, 8))
                self.cancel_item_edit_button.pack(side="left", padx=(7, 0))
            self._refresh_draft()
        finally:
            self._quote_history_suspended -= 1
        self._quote_history_snapshot = self._capture_quote_state()

    @staticmethod
    def _select_zero_duration_on_focus(event: tk.Event) -> None:
        if event.widget.get() == "0":
            event.widget.after_idle(
                lambda: event.widget.selection_range(0, "end")
                if event.widget.get() == "0"
                else None
            )

    def _resize_quote_form(self, event: tk.Event) -> None:
        self.quote_canvas.itemconfigure(self.quote_form_window, width=event.width)
        if hasattr(self, "item_field_cells"):
            self._layout_quote_fields(event.width)

    def _layout_quote_fields(self, width: int) -> None:
        compact = width < 760
        if compact == self.quote_layout_compact:
            return
        self.quote_layout_compact = compact
        order_columns = 2 if compact else 3
        for column in range(3):
            self.order_body.grid_columnconfigure(column, weight=1 if column < order_columns else 0)
        if compact:
            self.customer_cell.grid_configure(row=0, column=0, columnspan=2, padx=(0, 0))
            self.order_number_entry.master.grid_configure(row=1, column=0, columnspan=2, padx=0)
            self.notes_entry.master.grid_configure(row=2, column=0, columnspan=2, padx=0)
        else:
            self.customer_cell.grid_configure(row=0, column=0, columnspan=1, padx=5)
            self.order_number_entry.master.grid_configure(row=0, column=1, columnspan=1, padx=5)
            self.notes_entry.master.grid_configure(row=0, column=2, columnspan=1, padx=5)

        self._place_item_fields(compact)

    def _place_item_fields(self, compact: bool) -> None:
        for column in range(2):
            self.item_body.grid_columnconfigure(
                column,
                weight=1,
                uniform="item_sections" if not compact else "",
            )
        self.item_body.grid_columnconfigure(2, weight=0)
        if compact:
            self.item_details_panel.grid(
                row=2,
                column=0,
                columnspan=2,
                sticky="ew",
                pady=(8, 0),
            )
            self.item_calculation_panel.grid(
                row=3,
                column=0,
                columnspan=2,
                sticky="ew",
                pady=(10, 0),
            )
            separator_row = 4
            action_row = 5
        else:
            self.item_details_panel.grid(
                row=2,
                column=0,
                columnspan=1,
                sticky="nsew",
                padx=(0, 6),
                pady=(8, 0),
            )
            self.item_calculation_panel.grid(
                row=2,
                column=1,
                columnspan=1,
                sticky="nsew",
                padx=(6, 0),
                pady=(8, 0),
            )
            separator_row = 3
            action_row = 4
        self.mode_panel.grid(
            row=0,
            column=0,
            columnspan=2,
            sticky="ew",
            pady=(0, 4),
        )
        self.item_photo_cell.grid(
            row=2,
            column=0,
            columnspan=2,
            sticky="ew",
            padx=5,
            pady=5,
        )
        self.rate_hint_cell.grid(
            row=3,
            column=0,
            columnspan=2,
            sticky="ew",
            padx=5,
            pady=5,
        )
        self.item_action_separator.grid(
            row=separator_row,
            column=0,
            columnspan=2,
            sticky="ew",
            pady=(10, 0),
        )
        self.item_action_row.grid(
            row=action_row,
            column=0,
            columnspan=2,
            sticky="ew",
            pady=(8, 0),
        )

    def _resize_workspace(self, event: tk.Event) -> None:
        if event.widget is not self:
            return
        width = max(220, min(340, int(event.width * 0.27)))
        if self.sidebar.winfo_width() != width:
            self.sidebar.configure(width=width)
        if hasattr(self, "sidebar_order_label"):
            self.sidebar_order_label.configure(wraplength=max(160, width - 60))
        if hasattr(self, "sidebar_summary_label"):
            self.sidebar_summary_label.configure(wraplength=max(160, width - 60))
        if hasattr(self, "draft_card"):
            self._apply_sidebar_density(event.height)

    def _apply_sidebar_density(self, window_height: int) -> None:
        # Na niskich oknach chowamy elementy poboczne, aby lista pozycji zawsze miała miejsce.
        show_summary = window_height >= 780
        show_order_details = window_height >= 700
        show_new_order = window_height >= 640
        for widget, visible, options in (
            (self.sidebar_summary_label, show_summary, {"anchor": "w", "pady": (4, 10), "before": self.sidebar_new_order_button}),
            (self.sidebar_order_block, show_order_details, {"fill": "x", "before": self.draft_card}),
            (self.sidebar_new_order_button, show_new_order, {"fill": "x", "pady": (5, 0)}),
        ):
            if not widget.winfo_exists():
                continue
            try:
                if visible and not widget.winfo_manager():
                    widget.pack(**options)
                elif not visible and widget.winfo_manager():
                    widget.pack_forget()
            except tk.TclError:
                pass

    def _refresh_sidebar_order_details(self, *_args: object) -> None:
        if not hasattr(self, "sidebar_order_var"):
            return
        customer = self.customer_var.get().strip() if hasattr(self, "customer_var") else ""
        order_number = self.order_number_var.get().strip() if hasattr(self, "order_number_var") else ""
        item_count = len(self.draft_items)
        if customer or order_number:
            details = (
                f"Zleceniodawca: {customer or '—'}\n"
                f"Nr zamówienia: {order_number or '—'}"
            )
        else:
            details = "Zleceniodawca: —\nNr zamówienia: —"
        if item_count:
            details += f"\nPozycji w zamówieniu: {item_count}"
        self.sidebar_order_var.set(details)

    @staticmethod
    def _card(
        parent: tk.Widget,
        title: str,
        subtitle: str = "",
        title_variable: tk.StringVar | None = None,
        subtitle_variable: tk.StringVar | None = None,
        outline_color: str = BORDER,
        outline_width: int = 2,
    ) -> tuple[tk.Frame, tk.Frame]:
        outer = tk.Frame(
            parent,
            bg=WHITE,
            highlightthickness=outline_width,
            highlightbackground=outline_color,
        )
        top = tk.Frame(outer, bg=WHITE)
        top.pack(fill="x", padx=18, pady=(15, 10))
        tk.Frame(top, bg=BRAND_RED, width=3, height=28).pack(side="left", fill="y", padx=(0, 10))
        heading = tk.Frame(top, bg=WHITE)
        heading.pack(side="left", fill="x", expand=True)
        tk.Label(
            heading,
            text=title,
            textvariable=title_variable,
            bg=WHITE,
            fg=INK,
            font=("Segoe UI", 12, "bold"),
        ).pack(anchor="w")
        if subtitle or subtitle_variable is not None:
            tk.Label(
                heading,
                text=subtitle,
                textvariable=subtitle_variable,
                bg=WHITE,
                fg=MUTED,
                font=("Segoe UI", 9),
            ).pack(anchor="w", pady=(3, 0))
        tk.Frame(outer, bg=BORDER, height=1).pack(fill="x", padx=18)
        body = tk.Frame(outer, bg=WHITE, padx=18, pady=14)
        body.pack(fill="both", expand=True)
        return outer, body

    @staticmethod
    def _accent_outline(parent: tk.Widget) -> tk.Frame:
        return tk.Frame(
            parent,
            bg=WHITE,
            highlightthickness=1,
            highlightbackground=ACCENT,
        )

    @staticmethod
    def _form_section_heading(
        parent: tk.Widget,
        title: str,
        background: str = WHITE,
    ) -> tk.Frame:
        heading = tk.Frame(parent, bg=background)
        heading.grid_columnconfigure(1, weight=1)
        tk.Label(
            heading,
            text=title,
            bg=background,
            fg=ACCENT,
            font=("Segoe UI", 8, "bold"),
        ).grid(row=0, column=0, sticky="w", padx=(0, 12))
        tk.Frame(heading, bg=BORDER, height=1).grid(row=0, column=1, sticky="ew")
        return heading

    @staticmethod
    def _page_heading(parent: tk.Widget, title: str, subtitle: str) -> None:
        heading = tk.Frame(parent, bg=BACKGROUND)
        heading.pack(fill="x", pady=(0, 14))
        tk.Frame(heading, bg=BRAND_RED, width=4, height=38).pack(side="left", fill="y", padx=(0, 12))
        text = tk.Frame(heading, bg=BACKGROUND)
        text.pack(side="left", fill="x", expand=True)
        tk.Label(text, text=title, bg=BACKGROUND, fg=INK, font=("Segoe UI", 19, "bold")).pack(anchor="w")
        tk.Label(text, text=subtitle, bg=BACKGROUND, fg=MUTED, font=("Segoe UI", 9)).pack(anchor="w", pady=(3, 0))

    def _labeled_entry(
        self,
        parent: tk.Widget,
        label: str,
        variable: tk.StringVar,
        row: int,
        column: int,
        width: int = QUOTE_FIELD_ENTRY_WIDTH,
        show: str | None = None,
        stretch: bool = False,
        background: str = WHITE,
    ) -> ttk.Entry:
        cell = tk.Frame(parent, bg=background)
        cell.grid(row=row, column=column, sticky="ew", padx=5, pady=5)
        tk.Label(cell, text=label, bg=background, fg=MUTED, font=("Segoe UI", 8, "bold")).pack(anchor="w", pady=(0, 3))
        entry = ttk.Entry(cell, textvariable=variable, width=width, show=show)
        entry.pack(fill="x" if stretch else None, anchor="w")
        return entry

    def _build_quote_tab(self) -> None:
        self._page_heading(
            self.quote_form,
            "Wycena zamówienia",
            "Dodaj elementy, sprawdź koszt netto i brutto, a następnie zapisz ofertę.",
        )

        order_card, order_body = self._card(self.quote_form, "Dane zamówienia", "Informacje wspólne dla wszystkich pozycji.")
        order_card.pack(fill="x", pady=(0, 12))
        self.order_body = order_body
        self.customer_var = tk.StringVar()
        self.order_number_var = tk.StringVar()
        self.notes_var = tk.StringVar()
        self.customer_var.trace_add("write", self._refresh_sidebar_order_details)
        self.order_number_var.trace_add("write", self._refresh_sidebar_order_details)
        for column in range(3):
            order_body.grid_columnconfigure(column, weight=1)
        customer_cell = tk.Frame(order_body, bg=WHITE)
        self.customer_cell = customer_cell
        customer_cell.grid(row=0, column=0, sticky="ew", padx=5)
        tk.Label(customer_cell, text="Zleceniodawca", bg=WHITE, fg=MUTED, font=("Segoe UI", 8, "bold")).pack(anchor="w", pady=(0, 3))
        self.customer_combo = ttk.Combobox(
            customer_cell,
            textvariable=self.customer_var,
            width=QUOTE_FIELD_COMBO_WIDTH,
        )
        self.customer_combo.pack(fill="x")
        self.order_number_entry = self._labeled_entry(
            order_body,
            "Numer zamówienia klienta",
            self.order_number_var,
            0,
            1,
            stretch=True,
        )
        self.notes_entry = self._labeled_entry(
            order_body,
            "Uwagi dodatkowe (opcjonalnie)",
            self.notes_var,
            0,
            2,
            stretch=True,
        )
        self.notes_entry.bind(
            "<KeyRelease>",
            self._activate_hidden_test_demo,
            add="+",
        )
        item_card, item_body = self._card(
            self.quote_form,
            "Pozycja zamówienia",
            "Dane elementu, materiału i kalkulacji zebrane w czytelne sekcje.",
        )
        self.item_body = item_body
        item_card.pack(fill="x", pady=(0, 12))
        mode_background = resolve_theme_color(
            "#F4F7FB", self.app._dark_mode, self.settings
        )
        self.calculation_mode_var = tk.StringVar(value="per_piece")
        self.calculation_mode_description = tk.StringVar()
        mode_panel = tk.Frame(
            item_body,
            bg=mode_background,
            highlightthickness=1,
            highlightbackground=BORDER,
            padx=12,
            pady=10,
        )
        self.mode_panel = mode_panel
        mode_panel.grid_columnconfigure(1, weight=1)
        mode_row = tk.Frame(mode_panel, bg=mode_background)
        self.mode_row = mode_row
        mode_row.grid(row=0, column=0, columnspan=2, sticky="ew")
        tk.Label(
            mode_row,
            text="METODA KALKULACJI",
            bg=mode_background,
            fg=MUTED,
            font=("Segoe UI", 8, "bold"),
        ).pack(side="left", padx=(0, 10))
        mode_options = tk.Frame(mode_row, bg=mode_background)
        mode_options.pack(side="right")
        ttk.Radiobutton(
            mode_options,
            text="Sztuka",
            variable=self.calculation_mode_var,
            value="per_piece",
            command=self._update_calculation_form,
            style="Mode.TRadiobutton",
        ).pack(side="left", padx=(0, 6))
        ttk.Radiobutton(
            mode_options,
            text="Partia",
            variable=self.calculation_mode_var,
            value="whole_order",
            command=self._update_calculation_form,
            style="Mode.TRadiobutton",
        ).pack(side="left", padx=(0, 6))
        ttk.Radiobutton(
            mode_options,
            text="Pełna partia",
            variable=self.calculation_mode_var,
            value="full_batch",
            command=self._update_calculation_form,
            style="Mode.TRadiobutton",
        ).pack(side="left")
        self.mode_description_label = tk.Label(
            mode_panel,
            textvariable=self.calculation_mode_description,
            bg=mode_background,
            fg=MUTED,
            font=("Segoe UI", 9),
            anchor="w",
            justify="left",
        )
        self.mode_description_label.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(7, 0))
        self.operation_var = tk.StringVar(value=OPERATIONS[DEFAULT_OPERATION])
        self.item_vars = {
            "element_name": tk.StringVar(),
            "material": tk.StringVar(),
            "thickness_mm": tk.StringVar(),
            "quantity": tk.StringVar(value="1"),
            "price_per_kg": tk.StringVar(value=self.settings["price_per_kg"]),
            "used_weight_kg": tk.StringVar(),
            "material_basis": tk.StringVar(value="kg"),
            "price_per_m2": tk.StringVar(),
            "used_area_m2": tk.StringVar(),
            "dimension_1": tk.StringVar(),
            "dimension_2": tk.StringVar(),
            "bending_count": tk.StringVar(value="0"),
            "has_holes": tk.StringVar(value="0"),
            "hole_diameters": tk.StringVar(),
            "hours": tk.StringVar(value="0"),
            "minutes": tk.StringVar(value="0"),
            "seconds": tk.StringVar(value="0"),
            "burning_rate_per_hour": tk.StringVar(value=self.settings["burning_rate_per_hour"]),
            "vat_percent": tk.StringVar(value=self.settings["vat_percent"]),
        }
        basis_row = tk.Frame(mode_panel, bg=mode_background)
        basis_row.grid(row=2, column=0, columnspan=2, sticky="w", pady=(5, 0))
        tk.Label(basis_row, text="Materiał:", bg=mode_background, fg=MUTED).pack(side="left", padx=(0, 8))
        for value, label in (("kg", "Za kilogram"), ("m2", "Za m²")):
            ttk.Radiobutton(
                basis_row, text=label, variable=self.item_vars["material_basis"],
                value=value, command=self._update_calculation_form,
            ).pack(side="left", padx=(0, 8))
        section_background = "#F8FAFC"
        self.item_details_panel = tk.Frame(
            item_body,
            bg=section_background,
            highlightthickness=1,
            highlightbackground=BORDER,
            padx=12,
            pady=10,
        )
        self.item_calculation_panel = tk.Frame(
            item_body,
            bg=section_background,
            highlightthickness=1,
            highlightbackground=BORDER,
            padx=12,
            pady=10,
        )
        for panel in (self.item_details_panel, self.item_calculation_panel):
            for column in range(2):
                panel.grid_columnconfigure(column, weight=1, uniform="item_panel_fields")
        self.item_details_heading = self._form_section_heading(
            self.item_details_panel,
            "01  DANE ELEMENTU",
            section_background,
        )
        self.item_details_heading.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 5))
        self.item_details_body = tk.Frame(self.item_details_panel, bg=section_background)
        self.item_details_body.grid(row=1, column=0, columnspan=2, sticky="ew")
        for column in range(2):
            self.item_details_body.grid_columnconfigure(column, weight=1, uniform="item_detail_fields")
        self.item_calculation_heading = self._form_section_heading(
            self.item_calculation_panel,
            "02  KALKULACJA",
            section_background,
        )
        self.item_calculation_heading.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 5))
        self.item_calculation_body = tk.Frame(self.item_calculation_panel, bg=section_background)
        self.item_calculation_body.grid(row=1, column=0, columnspan=2, sticky="ew")
        for column in range(2):
            self.item_calculation_body.grid_columnconfigure(column, weight=1, uniform="item_calculation_fields")
        self.item_field_cells: dict[str, tk.Widget] = {}
        name_entry = self._labeled_entry(
            self.item_details_body,
            "Nazwa elementu *",
            self.item_vars["element_name"],
            1,
            0,
            stretch=True,
            background=section_background,
        )
        self.item_field_cells["element_name"] = name_entry.master
        name_entry.master.grid_configure(columnspan=2)
        self.item_name_entry = name_entry
        self.item_photo_cell = tk.Frame(self.item_details_body, bg=section_background)
        tk.Label(
            self.item_photo_cell,
            text="Zdjęcie (opcjonalnie)",
            bg=section_background,
            fg=MUTED,
            font=("Segoe UI", 8, "bold"),
        ).pack(anchor="w", pady=(0, 3))
        photo_actions = tk.Frame(self.item_photo_cell, bg=section_background)
        photo_actions.pack(fill="x")
        self.item_photo_button = ttk.Button(
            photo_actions,
            text="Dodaj zdjęcie",
            command=self.choose_item_photo,
        )
        self.item_photo_button.pack(side="left")
        self.item_photo_label = tk.Label(
            photo_actions,
            text="Brak zdjęcia",
            bg=section_background,
            fg=MUTED,
            font=("Segoe UI", 8),
            anchor="w",
        )
        self.item_photo_label.pack(side="left", padx=(8, 0), fill="x", expand=True)
        self.item_photo_remove_button = ttk.Button(
            photo_actions,
            text="Usuń",
            style="Quiet.TButton",
            command=self.clear_item_photo,
        )
        self.item_photo_remove_button.pack(side="right")
        self.item_photo_remove_button.configure(state="disabled")
        self.item_photo_image: ImageTk.PhotoImage | None = None
        material_cell = tk.Frame(self.item_details_body, bg=section_background)
        material_cell.grid(row=3, column=0, sticky="ew", padx=5, pady=5)
        tk.Label(
            material_cell,
            text="Materiał / gatunek",
            bg=section_background,
            fg=MUTED,
            font=("Segoe UI", 8, "bold"),
        ).pack(anchor="w", pady=(0, 3))
        self.material_combo = ttk.Combobox(
            material_cell,
            textvariable=self.item_vars["material"],
            width=QUOTE_FIELD_COMBO_WIDTH,
        )
        self.material_combo.pack(anchor="w")
        self.material_combo.bind(
            "<<ComboboxSelected>>", self._select_library_material, add="+"
        )
        self.item_field_cells["material"] = material_cell
        self._refresh_material_choices()
        self.item_field_cells["thickness_mm"] = self._labeled_entry(
            self.item_details_body,
            "Grubość (mm)",
            self.item_vars["thickness_mm"],
            3,
            1,
            background=section_background,
        ).master
        self.quantity_cell = tk.Frame(self.item_details_body, bg=section_background)
        self.quantity_label = tk.Label(
            self.quantity_cell,
            text="Ilość (szt.) *",
            bg=section_background,
            fg=MUTED,
            font=("Segoe UI", 8, "bold"),
        )
        self.quantity_label.pack(anchor="w", pady=(0, 3))
        self.quantity_entry = ttk.Entry(
            self.quantity_cell,
            textvariable=self.item_vars["quantity"],
            width=QUOTE_FIELD_ENTRY_WIDTH,
        )
        self.quantity_entry.pack(anchor="w")
        self.quantity_cell.grid(row=4, column=0, sticky="ew", padx=5, pady=5)
        self.weight_entry = self._labeled_entry(
            self.item_details_body,
            "Masa jednej sztuki (kg) *",
            self.item_vars["used_weight_kg"],
            4,
            1,
            background=section_background,
        )
        self.item_field_cells["used_weight_kg"] = self.weight_entry.master
        self.item_field_cells["used_area_m2"] = self.weight_entry.master
        operation_cell = tk.Frame(self.item_details_body, bg=section_background)
        operation_cell.grid(row=5, column=0, sticky="ew", padx=5, pady=5)
        tk.Label(
            operation_cell,
            text="Operacja na elemencie",
            bg=section_background,
            fg=MUTED,
            font=("Segoe UI", 8, "bold"),
        ).pack(anchor="w", pady=(0, 3))
        self.operation_combo = ttk.Combobox(
            operation_cell,
            textvariable=self.operation_var,
            values=list(OPERATIONS.values()),
            state="readonly",
            width=QUOTE_FIELD_COMBO_WIDTH,
        )
        self.operation_combo.pack(anchor="w")
        self.operation_var.trace_add("write", lambda *_args: self._update_bending_field())
        self.item_field_cells["operation"] = operation_cell
        self.bending_price_var = tk.StringVar(value="")
        self.bending_count_cell = tk.Frame(self.item_details_body, bg=section_background)
        self.bending_count_cell.grid(row=5, column=1, sticky="ew", padx=5, pady=5)
        self.bending_count_cell.grid_columnconfigure(0, weight=1)
        self.bending_count_cell.grid_columnconfigure(1, weight=1)
        tk.Label(
            self.bending_count_cell,
            text="Gięcia na 1 szt.",
            bg=section_background,
            fg=MUTED,
            font=("Segoe UI", 8, "bold"),
        ).grid(row=0, column=0, sticky="w", pady=(0, 3))
        self.bending_count_entry = ttk.Entry(
            self.bending_count_cell,
            textvariable=self.item_vars["bending_count"],
            width=8,
        )
        self.bending_count_entry.grid(row=1, column=0, sticky="w")
        tk.Label(
            self.bending_count_cell,
            text="Cena za 1 gięcie (netto)",
            bg=section_background,
            fg=MUTED,
            font=("Segoe UI", 8, "bold"),
        ).grid(row=0, column=1, sticky="w", padx=(10, 0), pady=(0, 3))
        self.bending_price_entry = ttk.Entry(
            self.bending_count_cell,
            textvariable=self.bending_price_var,
            width=12,
            state="readonly",
            takefocus=False,
        )
        self.bending_price_entry.grid(row=1, column=1, sticky="w", padx=(10, 0))
        tk.Label(
            self.bending_count_cell,
            text="Cenę zmienisz w Ustawieniach",
            bg=section_background,
            fg=MUTED,
            font=("Segoe UI", 8),
        ).grid(row=2, column=0, columnspan=2, sticky="w", pady=(2, 0))
        self.item_field_cells["bending_count"] = self.bending_count_cell
        self.dimensions_cell = tk.Frame(self.item_details_body, bg=section_background)
        self.dimensions_cell.grid(row=6, column=0, sticky="ew", padx=5, pady=5)
        tk.Label(
            self.dimensions_cell,
            text="Wymiary (mm)",
            bg=section_background,
            fg=MUTED,
            font=("Segoe UI", 8, "bold"),
        ).pack(anchor="w", pady=(0, 3))
        dimensions_row = tk.Frame(self.dimensions_cell, bg=section_background)
        dimensions_row.pack(fill="x")
        self.dimensions_entries = []
        for index, key in enumerate(("dimension_1", "dimension_2")):
            dimension_entry = ttk.Entry(
                dimensions_row,
                textvariable=self.item_vars[key],
                width=8,
                justify="center",
            )
            dimension_entry.pack(side="left", fill="x", expand=True)
            self.dimensions_entries.append(dimension_entry)
            if index == 0:
                tk.Label(dimensions_row, text="×", bg=section_background, fg=MUTED).pack(
                    side="left",
                    padx=5,
                )
        self.dimensions_entry = self.dimensions_entries[0]
        self.item_field_cells["dimensions"] = self.dimensions_cell
        holes_cell = tk.Frame(self.item_details_body, bg=section_background)
        holes_cell.grid(row=6, column=1, sticky="ew", padx=5, pady=5)
        tk.Label(
            holes_cell,
            text="Otwory",
            bg=section_background,
            fg=MUTED,
            font=("Segoe UI", 8, "bold"),
        ).pack(anchor="w", pady=(0, 3))
        ttk.Checkbutton(
            holes_cell,
            text="Element ma otwory",
            variable=self.item_vars["has_holes"],
            onvalue="1",
            offvalue="0",
            command=self._update_holes_field,
        ).pack(anchor="w")
        self.hole_diameters_cell = tk.Frame(self.item_details_body, bg=section_background)
        tk.Label(
            self.hole_diameters_cell,
            text="Średnice otworów fi (mm), po przecinku",
            bg=section_background,
            fg=MUTED,
            font=("Segoe UI", 8, "bold"),
        ).pack(anchor="w", pady=(0, 3))
        self.hole_diameters_entry = ttk.Entry(
            self.hole_diameters_cell,
            textvariable=self.item_vars["hole_diameters"],
            width=QUOTE_FIELD_ENTRY_WIDTH,
        )
        self.hole_diameters_entry.pack(anchor="w")
        self.item_field_cells["hole_diameters"] = self.hole_diameters_cell
        self.weight_label = self.weight_entry.master.winfo_children()[0]
        price_entry = self._labeled_entry(
            self.item_calculation_body,
            f"Cena materiału ({self.quote_currency}/kg)",
            self.item_vars["price_per_kg"],
            1,
            1,
            background=section_background,
        )
        self.price_per_kg_label = price_entry.master.winfo_children()[0]
        self.material_price_entry = price_entry
        self.item_field_cells["price_per_kg"] = price_entry.master
        self.item_field_cells["price_per_m2"] = price_entry.master
        time_cell = tk.Frame(self.item_calculation_body, bg=section_background)
        self.time_cell = time_cell
        time_cell.grid(row=1, column=0, sticky="ew", padx=5, pady=5)
        self.time_label = tk.Label(time_cell, text="Czas palenia jednej sztuki *", bg=section_background, fg=MUTED, font=("Segoe UI", 8, "bold"))
        self.time_label.pack(anchor="w", pady=(0, 3))
        time_row = tk.Frame(time_cell, bg=section_background)
        time_row.pack(fill="x")
        time_entries = []
        for key, width in (("hours", 4), ("minutes", 3), ("seconds", 3)):
            time_entry = ttk.Entry(time_row, textvariable=self.item_vars[key], width=width, justify="center")
            time_entry.pack(side="left")
            time_entries.append(time_entry)
            time_entry.bind("<FocusIn>", self._select_zero_duration_on_focus, add="+")
            time_entry._wheel_minimum = Decimal("0")
            if key in {"minutes", "seconds"}:
                time_entry._wheel_maximum = Decimal("59")
            if key != "seconds":
                tk.Label(time_row, text=":", bg=section_background, fg=MUTED).pack(side="left", padx=4)
        self.time_entries = time_entries
        rate_entry = self._labeled_entry(
            self.item_calculation_body,
            f"Stawka palenia ({self.quote_currency}/godz.)",
            self.item_vars["burning_rate_per_hour"],
            2,
            0,
            background=section_background,
        )
        self.burning_rate_label = rate_entry.master.winfo_children()[0]
        vat_entry = self._labeled_entry(
            self.item_calculation_body,
            "VAT (%)",
            self.item_vars["vat_percent"],
            2,
            1,
            background=section_background,
        )
        self.item_field_cells["burning_rate_per_hour"] = rate_entry.master
        self.item_field_cells["vat_percent"] = vat_entry.master
        self.rate_hint_cell = tk.Frame(self.item_calculation_body, bg=section_background)
        tk.Label(
            self.rate_hint_cell,
            text="Stawki kg i palenia\nzmienisz w Ustawieniach",
            bg=section_background,
            fg=MUTED,
            font=("Segoe UI", 8),
            justify="left",
        ).pack(anchor="w")
        self.item_action_separator = tk.Frame(item_body, bg=BORDER, height=1)
        # Stawki zmienia się tylko w Ustawieniach.
        for locked_entry in (price_entry, rate_entry, vat_entry):
            locked_entry.configure(state="readonly")
        for numeric_entry in (
            self.quantity_entry,
            self.bending_count_entry,
            *self.dimensions_entries,
            self.weight_entry,
            *self.time_entries,
            price_entry,
            rate_entry,
            vat_entry,
        ):
            numeric_entry._wheel_minimum = Decimal("0")
        self.quantity_entry._wheel_minimum = Decimal("1")
        vat_entry._wheel_maximum = Decimal("100")
        self._item_focus_chain = [
            self.customer_combo,
            self.order_number_entry,
            self.notes_entry,
            self.item_field_cells["element_name"].winfo_children()[1],
            self.material_combo,
            self.item_field_cells["thickness_mm"].winfo_children()[1],
            self.quantity_entry,
            self.weight_entry,
            self.bending_count_entry,
            *self.dimensions_entries,
            price_entry,
            *time_entries,
        ]
        for chain_widget in self._item_focus_chain:
            chain_widget.bind("<Tab>", lambda event: self._focus_chain_step(event, 1), add="+")
            chain_widget.bind("<Shift-Tab>", lambda event: self._focus_chain_step(event, -1), add="+")
            chain_widget.bind("<ISO_Left_Tab>", lambda event: self._focus_chain_step(event, -1), add="+")
        self.item_action_row = tk.Frame(item_body, bg=WHITE)
        self.add_item_button = ttk.Button(self.item_action_row, text="＋  Dodaj pozycję", style="Primary.TButton", command=self.add_item)
        self.add_item_button.pack(side="right")
        self.add_edited_item_button = ttk.Button(
            self.item_action_row,
            text="＋  Dodaj jako nową pozycję",
            command=self.add_edited_item_as_new,
        )
        self.add_edited_item_button.pack(side="right", padx=(0, 8))
        self.add_edited_item_button.pack_forget()
        self.cancel_item_edit_button = ttk.Button(
            self.item_action_row,
            text="Anuluj edycję",
            command=self.cancel_draft_item_edit,
        )
        self.cancel_item_edit_button.pack(side="right", padx=(0, 8))
        self.cancel_item_edit_button.pack_forget()
        self._place_item_fields(self.quote_layout_compact)
        self._update_calculation_form()

        draft_card, draft_body = self._card(self.sidebar, "Elementy zamówienia")
        self.draft_card = draft_card
        draft_card.pack(fill="both", expand=True, padx=12, pady=(0, 0))
        columns = ("element", "scope", "gross")
        draft_table = self._accent_outline(draft_body)
        draft_table.pack(fill="both", expand=True)
        self.draft_tree = ttk.Treeview(draft_table, columns=columns, show="headings", height=3, selectmode="browse")
        self.draft_tree.tag_configure("striped", background="#F7F9FC")
        for key, title, width in (
            ("element", "Element", 100),
            ("scope", "Ilość", 55),
            ("gross", "Brutto", 76),
        ):
            self.draft_tree.heading(key, text=title)
            self.draft_tree.column(
                key,
                width=width,
                minwidth=70 if key == "element" else (48 if key == "scope" else 65),
                stretch=key == "element",
                anchor="e" if key in ("scope", "gross") else "w",
            )
        draft_scroll = ttk.Scrollbar(draft_table, orient="vertical", command=self.draft_tree.yview)
        self.draft_tree.configure(yscrollcommand=draft_scroll.set)
        self.draft_tree.pack(side="left", fill="both", expand=True)
        draft_scroll.pack(side="right", fill="y")
        self.draft_tree.bind("<Double-1>", lambda _event: self.edit_draft_item())
        self.draft_tree.bind("<Delete>", lambda _event: self.remove_draft_item())
        self.draft_tree.bind("<Button-3>", self._show_draft_context_menu)

        footer = tk.Frame(self.sidebar, bg=WHITE, padx=18, pady=14, highlightthickness=1, highlightbackground=BORDER)
        self.sidebar_footer = footer
        self.summary_var = tk.StringVar(value="Dodaj pozycję, aby zobaczyć podsumowanie.")
        self.gross_var = tk.StringVar(value="—")
        tk.Label(footer, text="WARTOŚĆ BRUTTO", bg=WHITE, fg=MUTED, font=("Segoe UI", 8, "bold")).pack(anchor="w")
        tk.Label(footer, textvariable=self.gross_var, bg=WHITE, fg=ACCENT, font=("Segoe UI", 20, "bold")).pack(anchor="w", pady=(1, 0))
        self.sidebar_summary_label = tk.Label(
            footer,
            textvariable=self.summary_var,
            bg=WHITE,
            fg=MUTED,
            font=("Segoe UI", 8),
            wraplength=260,
            justify="left",
        )
        self.sidebar_summary_label.pack(anchor="w", pady=(4, 10))
        self.sidebar_new_order_button = ttk.Button(footer, text="Nowe zamówienie", style="Quiet.TButton", command=self.clear_form)
        self.sidebar_new_order_button.pack(fill="x", pady=(5, 0))
        footer.pack(side="bottom", fill="x", padx=12, pady=12, before=self.draft_card)
        self._sidebar_density_after_id = self.after_idle(
            lambda: self._apply_sidebar_density(self.winfo_height())
        )

    def _build_history_tab(self) -> None:
        self._page_heading(
            self.history_tab,
            "Historia wycen",
            "Przeciągnij separator, aby zmienić szerokość listy i panelu akcji.",
        )
        card, body = self._card(self.history_tab, "Zapisane zamówienia")
        self.history_card = card
        card.pack(fill="both", expand=True)
        search_row = ttk.Frame(body)
        search_row.pack(fill="x", pady=(0, 10))
        ttk.Label(search_row, text="Szukaj").pack(side="left", padx=(0, 8))
        self.history_search = tk.StringVar()
        search_entry = ttk.Entry(search_row, textvariable=self.history_search)
        search_entry.pack(side="left", fill="x", expand=True)
        self.history_search.trace_add("write", lambda *_args: self.refresh_history())

        self.history_panes = ttk.Panedwindow(body, orient="horizontal")
        self.history_panes.pack(fill="both", expand=True)
        list_panel = ttk.Frame(self.history_panes, padding=(0, 0, 8, 0))
        options_panel = ttk.Frame(self.history_panes, padding=(8, 0, 0, 0))
        self.history_panes.add(list_panel, weight=4)
        self.history_panes.add(options_panel, weight=1)
        self.history_panes.bind("<Configure>", self._position_history_sash, add="+")
        self._history_sash_positioned = False
        list_panel.grid_rowconfigure(0, weight=1)
        list_panel.grid_columnconfigure(0, weight=1)

        columns = ("quote", "date", "customer", "order", "count", "net", "gross")
        history_table = self._accent_outline(list_panel)
        history_table.grid(row=0, column=0, sticky="nsew")
        self.history_tree = ttk.Treeview(history_table, columns=columns, show="headings", height=7, selectmode="browse")
        self.history_tree.tag_configure("striped", background="#F7F9FC")
        for key, title, width in (
            ("quote", "Numer wyceny", 135),
            ("date", "Data", 130),
            ("customer", "Zleceniodawca", 185),
            ("order", "Nr zamówienia", 140),
            ("count", "Pozycje", 75),
            ("net", "Netto", 120),
            ("gross", "Brutto", 120),
        ):
            self.history_tree.heading(key, text=title)
            self.history_tree.column(key, width=width, anchor="e" if key in ("count", "net", "gross") else "w")
        history_table.grid_rowconfigure(0, weight=1)
        history_table.grid_columnconfigure(0, weight=1)
        scroll = ttk.Scrollbar(history_table, orient="vertical", command=self.history_tree.yview)
        horizontal_scroll = ttk.Scrollbar(history_table, orient="horizontal", command=self.history_tree.xview)
        self.history_tree.configure(
            yscrollcommand=scroll.set,
            xscrollcommand=horizontal_scroll.set,
        )
        self.history_tree.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")
        horizontal_scroll.grid(row=1, column=0, sticky="ew")
        self.history_tree.bind("<Double-1>", lambda _event: self.load_selected_estimate())
        self.history_tree.bind("<<TreeviewSelect>>", self.show_selected_items)

        options_canvas = tk.Canvas(options_panel, bg=WHITE, highlightthickness=0, borderwidth=0)
        options_scroll = ttk.Scrollbar(options_panel, orient="vertical", command=options_canvas.yview)
        options_canvas.configure(yscrollcommand=options_scroll.set)
        options_canvas.pack(side="left", fill="both", expand=True)
        options_scroll.pack(side="right", fill="y")
        self.history_options = ttk.Frame(options_canvas)
        options_window = options_canvas.create_window((0, 0), window=self.history_options, anchor="nw")
        self.history_options.bind(
            "<Configure>",
            lambda _event: options_canvas.configure(scrollregion=options_canvas.bbox("all")),
        )
        options_canvas.bind(
            "<Configure>",
            lambda event: options_canvas.itemconfigure(options_window, width=event.width),
        )
        ttk.Label(self.history_options, text="OPCJE WYCENY", style="CardTitle.TLabel").pack(anchor="w", pady=(4, 10))
        self.history_detail = tk.StringVar(value="Zaznacz wycenę, aby zobaczyć pozycje.")
        detail_box = tk.Frame(self.history_options, bg=WHITE, padx=10, pady=10, highlightthickness=1, highlightbackground=BORDER)
        detail_box.pack(fill="x", pady=(0, 12))
        ttk.Label(
            detail_box,
            textvariable=self.history_detail,
            style="Card.TLabel",
            wraplength=240,
            justify="left",
        ).pack(fill="x", anchor="w")
        for text, command, style in (
            ("Otwórz / edytuj", self.load_selected_estimate, "Primary.TButton"),
            ("Podgląd oferty", self.preview_selected_estimate, "TButton"),
            ("Kopiuj do nowej", self.copy_selected_estimate, "TButton"),
            ("Eksport CSV", self.export_csv, "TButton"),
            ("Eksport PDF", self.export_pdf, "TButton"),
        ):
            ttk.Button(
                self.history_options,
                text=text,
                command=command,
                style=style,
            ).pack(fill="x", pady=3)
        ttk.Separator(self.history_options).pack(fill="x", pady=(12, 9))
        ttk.Button(
            self.history_options,
            text="Usuń wycenę",
            style="Danger.TButton",
            command=self.delete_selected_estimate,
        ).pack(fill="x", pady=(4, 8))

    def _position_history_sash(self, _event: tk.Event | None = None) -> None:
        if self._history_sash_positioned or self.history_panes.winfo_width() < 300:
            return
        self.history_panes.sashpos(0, int(self.history_panes.winfo_width() * 0.68))
        self._history_sash_positioned = True

    def _build_size_slider(
        self,
        parent: tk.Misc,
        title: str,
        minimum: int,
        maximum: int,
        initial: int,
        on_change: Any,
        on_release: Any,
        unit: str = "mm",
        length: int = 320,
    ) -> "SizeSlider":
        card = tk.Frame(parent, bg=WHITE, highlightbackground=BORDER, highlightthickness=1)
        card.pack(fill="x", pady=(0, 10))
        inner = tk.Frame(card, bg=WHITE, padx=14, pady=8)
        inner.pack(fill="x")
        tk.Label(inner, text=title, bg=WHITE, fg=MUTED, font=("Segoe UI", 8, "bold")).pack(side="left")
        value_var = tk.StringVar(value=f"{initial} {unit}")
        tk.Label(
            inner, textvariable=value_var, bg="#E8EEF8", fg=NAVY_DARK,
            font=("Segoe UI", 9, "bold"), padx=10, pady=2, width=6,
        ).pack(side="right")
        tk.Label(inner, text=f"{maximum}", bg=WHITE, fg=MUTED, font=("Segoe UI", 8)).pack(side="right", padx=(6, 12))
        number_var = tk.IntVar(value=initial)
        scale = ttk.Scale(
            inner, from_=minimum, to=maximum, orient="horizontal",
            variable=number_var, command=on_change, length=length,
        )
        scale.pack(side="right", padx=(12, 0))
        tk.Label(inner, text=f"{minimum}", bg=WHITE, fg=MUTED, font=("Segoe UI", 8)).pack(side="right", padx=(12, 0))
        scale.bind("<ButtonRelease-1>", on_release)
        scale.bind("<KeyRelease>", on_release)
        return SizeSlider(number_var, value_var, scale)

    def _build_summary_tab(self) -> None:
        self._page_heading(
            self.summary_tab,
            "Podsumowanie i podgląd oferty",
            "Zaznacz „Oferta dla biura”, aby eksportować lub drukować wersję ze wszystkimi parametrami wyceny.",
        )
        actions = tk.Frame(self.summary_tab, bg=BACKGROUND)
        actions.pack(fill="x", pady=(0, 10))
        ttk.Button(actions, text="←  Wróć do edycji", command=self._return_to_estimate_edit).pack(side="left")
        ttk.Button(actions, text="Eksport CSV", command=self.export_summary_csv).pack(side="left", padx=(7, 0))
        ttk.Button(actions, text="Eksport PDF", style="Primary.TButton", command=self.export_summary_pdf).pack(side="left", padx=(7, 0))
        ttk.Button(actions, text="Drukuj ofertę", command=self.print_summary_pdf).pack(side="left", padx=(7, 0))
        ttk.Button(actions, text="Generuj WZ", command=self._open_delivery_note).pack(side="left", padx=(7, 0))
        ttk.Button(actions, text="Kopiuj do nowej", command=self.copy_summary_estimate).pack(side="left", padx=(7, 0))
        self.summary_status_var = tk.StringVar(value="")
        ttk.Label(actions, textvariable=self.summary_status_var, style="Subtitle.TLabel").pack(side="right")
        offer_actions = tk.Frame(self.summary_tab, bg=BACKGROUND)
        offer_actions.pack(fill="x", pady=(0, 10))
        self.office_offer_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            offer_actions,
            text="Oferta dla biura — pełne parametry wyceny",
            variable=self.office_offer_var,
        ).pack(side="left")
        ttk.Button(
            offer_actions,
            text="Drukuj obie oferty",
            command=self.print_both_summary_pdfs,
        ).pack(side="right")

        try:
            start_width = int(photo_width_mm(self.settings))
        except (TypeError, ValueError):
            start_width = PHOTO_WIDTH_DEFAULT_MM
        (
            self.photo_width_var,
            self.photo_width_label_var,
            self.photo_width_scale,
        ) = self._build_size_slider(
            self.summary_tab,
            "Wielkość zdjęć w ofercie",
            PHOTO_WIDTH_MIN_MM,
            PHOTO_WIDTH_MAX_MM,
            start_width,
            self._on_photo_width_change,
            self._save_photo_width,
        ).values
        self.photo_width_slider_card = self.photo_width_scale.master.master

        office_controls = tk.Frame(self.summary_tab, bg=BACKGROUND)
        office_controls.pack(fill="x", pady=(0, 10))
        office_controls.columnconfigure(0, weight=1)
        office_controls.columnconfigure(1, weight=1)
        office_row_controls = tk.Frame(office_controls, bg=BACKGROUND)
        office_row_controls.grid(row=0, column=0, sticky="ew", padx=(0, 5))
        office_font_controls = tk.Frame(office_controls, bg=BACKGROUND)
        office_font_controls.grid(row=0, column=1, sticky="ew", padx=(5, 0))

        try:
            office_row_height = int(office_row_height_mm(self.settings))
        except (TypeError, ValueError):
            office_row_height = OFFICE_ROW_HEIGHT_DEFAULT_MM
        (
            self.office_row_height_var,
            self.office_row_height_label_var,
            self.office_row_height_scale,
        ) = self._build_size_slider(
            office_row_controls,
            "Wysokość wierszy w ofercie biurowej",
            OFFICE_ROW_HEIGHT_MIN_MM,
            OFFICE_ROW_HEIGHT_MAX_MM,
            office_row_height,
            self._on_office_row_height_change,
            self._save_office_row_height,
            length=150,
        ).values
        self.office_row_height_slider_card = self.office_row_height_scale.master.master

        try:
            office_font_scale = office_font_scale_percent(self.settings)
        except (TypeError, ValueError):
            office_font_scale = OFFICE_FONT_SCALE_DEFAULT_PERCENT
        (
            self.office_font_scale_var,
            self.office_font_scale_label_var,
            self.office_font_scale_scale,
        ) = self._build_size_slider(
            office_font_controls,
            "Skala czcionki oferty biurowej",
            OFFICE_FONT_SCALE_MIN_PERCENT,
            OFFICE_FONT_SCALE_MAX_PERCENT,
            office_font_scale,
            self._on_office_font_scale_change,
            self._save_office_font_scale,
            unit="%",
            length=150,
        ).values
        self.office_font_scale_slider_card = self.office_font_scale_scale.master.master
        self.office_controls_card = office_controls
        office_controls.pack_forget()
        self.office_offer_var.trace_add("write", self._on_office_offer_toggle)

        self.preview_title_var = tk.StringVar(value="Oferta dla klienta")
        self.preview_subtitle_var = tk.StringVar(
            value="Kwoty są prezentowane zgodnie z wybranym sposobem wyceny; szczegóły kosztów wewnętrznych nie są pokazywane."
        )
        preview_card, preview_body = self._card(
            self.summary_tab,
            "Oferta dla klienta",
            "Kwoty są prezentowane zgodnie z wybranym sposobem wyceny; szczegóły kosztów wewnętrznych nie są pokazywane.",
            title_variable=self.preview_title_var,
            subtitle_variable=self.preview_subtitle_var,
        )
        self.preview_card = preview_card
        preview_card.pack(fill="both", expand=True)
        preview_frame = tk.Frame(preview_body, bg="#E7EDF4")
        preview_frame.pack(fill="both", expand=True)
        self.preview_canvas = tk.Canvas(
            preview_frame,
            bg="#E7EDF4",
            highlightthickness=0,
            borderwidth=0,
        )
        preview_scroll = ttk.Scrollbar(preview_frame, orient="vertical", command=self.preview_canvas.yview)
        self.preview_canvas.configure(yscrollcommand=preview_scroll.set)
        self.preview_canvas.pack(side="left", fill="both", expand=True)
        preview_scroll.pack(side="right", fill="y")
        self._preview_resize_after_id: str | None = None
        self.preview_canvas.bind("<Configure>", self._schedule_estimate_preview)

def main() -> int:
    test_worker_argument = next(
        (argument for argument in sys.argv[1:] if argument.startswith("--test-worker=")),
        None,
    )
    if test_worker_argument is not None:
        from run_tests import append_event_file, run_worker

        event_file = Path(test_worker_argument.split("=", 1)[1])
        return run_worker(lambda event: append_event_file(event_file, event))
    try:
        storage = Storage()
        migrate_legacy_feedback(storage)
        local_user_id, _username = storage.get_desktop_user()
        startup_settings = storage.get_settings(local_user_id)
        ensure_export_directories(startup_settings)
        if startup_settings.get("dpi_awareness") != "0":
            enable_dpi_awareness()
    except (OSError, sqlite3.Error, ValueError) as error:
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror("BlachCalc — błąd uruchamiania", f"Nie można przygotować lokalnych danych:\n{error}")
        root.destroy()
        return 1

    try:
        storage.create_backup_if_stale()
    except (OSError, sqlite3.Error):
        pass

    try:
        app = BlachCalcApp(storage)
    except (OSError, sqlite3.Error, ValueError) as error:
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror("BlachCalc — błąd uruchamiania", f"Nie można przygotować lokalnego profilu:\n{error}")
        root.destroy()
        return 1
    app.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
