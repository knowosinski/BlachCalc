import os
import re
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Any
from urllib.parse import quote, urlencode

from dashboard_shared import ACCENT, BACKGROUND, BORDER, INK, WHITE, theme_color
from feedback_store import FeedbackWorkbook, feedback_workbook_path


FEEDBACK_RECIPIENT = "k.nowosinski@izotechnika-cnc.pl"
FEEDBACK_CATEGORIES = ("Błąd", "Propozycja", "Ulepszenie", "Inne")
MAX_FEEDBACK_LENGTH = 5000


def add_feedback_tooltip(button: tk.Widget) -> None:
    tooltip: tk.Toplevel | None = None
    timer: str | None = None

    def hide(_event: tk.Event | None = None) -> None:
        nonlocal tooltip, timer
        if timer is not None:
            button.after_cancel(timer)
            timer = None
        if tooltip is not None:
            if tooltip.winfo_exists():
                tooltip.destroy()
            tooltip = None

    def show() -> None:
        nonlocal tooltip, timer
        timer = None
        tooltip = tk.Toplevel(button)
        tooltip._feedback_auxiliary = True
        tooltip.overrideredirect(True)
        tooltip.geometry(f"+{button.winfo_rootx()}+{button.winfo_rooty() + button.winfo_height()}")
        tk.Label(tooltip, text="Zgłoś problem", bg="#FFF8D6", fg="#202020", relief="solid", borderwidth=1, padx=6, pady=3).pack()

    def schedule(_event: tk.Event) -> None:
        nonlocal timer
        hide()
        timer = button.after(500, show)

    button.bind("<Enter>", schedule, add="+")
    button.bind("<Leave>", hide, add="+")
    button.bind("<ButtonPress>", hide, add="+")
    button.bind("<Destroy>", hide, add="+")


def add_window_feedback_button(app: Any, event: tk.Event) -> None:
    window = event.widget
    if not isinstance(window, tk.Toplevel) or getattr(window, "_feedback_auxiliary", False):
        return
    if getattr(window, "_feedback_button", None) is not None:
        return
    button = ttk.Button(
        window, text="⚑", width=3, takefocus=False,
        command=lambda: app.open_feedback(window.title() or "Okno aplikacji", parent=window),
    )
    window._feedback_button = button
    button.place(relx=1.0, x=-6, y=6, anchor="ne")
    add_feedback_tooltip(button)


def _app_color(app: Any, color: str) -> str:
    return theme_color(color, app._dark_mode, app._theme_settings)


def send_feedback_workbook(parent: Any, workbook_path: Path) -> None:
    if not workbook_path.is_file():
        messagebox.showwarning(
            "Wysyłanie feedbacku",
            f"Nie znaleziono pliku ze zgłoszeniami:\n{workbook_path}",
            parent=parent,
        )
        return

    mailto = "mailto:" + FEEDBACK_RECIPIENT + "?" + urlencode(
        {
            "subject": "Feedback BlachCalc",
            "body": "W załączniku przesyłam zbiorczą bazę zgłoszeń BlachCalc.",
        },
        quote_via=quote,
    )
    try:
        opened = webbrowser.open(mailto)
    except (OSError, webbrowser.Error) as error:
        opened = False
        mail_error = str(error)
    else:
        mail_error = ""

    try:
        os.startfile(str(workbook_path.parent))
    except OSError as error:
        messagebox.showwarning(
            "Folder feedbacku",
            f"Nie udało się otworzyć folderu z plikiem Excel:\n{error}\n\n"
            f"Plik znajduje się tutaj:\n{workbook_path}",
            parent=parent,
        )

    if opened:
        messagebox.showinfo(
            "Wysyłanie feedbacku",
            f"Dołącz ręcznie plik:\n{workbook_path}\n\n"
            "Sprawdź szkic w programie pocztowym i wyślij wiadomość.",
            parent=parent,
        )
    else:
        messagebox.showwarning(
            "Wysyłanie feedbacku",
            "Nie udało się otworzyć szkicu wiadomości. Wyślij plik ręcznie "
            f"na adres {FEEDBACK_RECIPIENT}:\n{workbook_path}"
            + (f"\n\n{mail_error}" if mail_error else ""),
            parent=parent,
        )


class FeedbackDialog:
    def __init__(
        self, app: Any, workbook_path: str | Path | None = None, panel: str = "Nieznany",
        parent: tk.Misc | None = None,
    ) -> None:
        self.app = app
        self.panel = panel
        self.feedback_workbook = FeedbackWorkbook(workbook_path or feedback_workbook_path())
        previous_grab = app.grab_current()
        owner = parent or previous_grab or app
        self.dialog = tk.Toplevel(owner)
        self.dialog._feedback_auxiliary = True
        self.dialog.title("Feedback do BlachCalc")
        self.dialog.transient(owner)
        self.dialog.configure(background=_app_color(app, BACKGROUND))
        self.dialog.resizable(True, True)
        width = min(680, max(1, app.winfo_screenwidth() - 40))
        height = min(620, max(1, app.winfo_screenheight() - 80))
        self.dialog.minsize(min(560, width), min(480, height))
        x = max(0, (app.winfo_screenwidth() - width) // 2)
        y = max(0, (app.winfo_screenheight() - height) // 2)
        self.dialog.geometry(f"{width}x{height}+{x}+{y}")
        self.dialog.grab_set()
        if previous_grab is not None:
            def restore_grab(event: tk.Event) -> None:
                if event.widget is self.dialog and previous_grab.winfo_exists():
                    previous_grab.grab_set()
            self.dialog.bind("<Destroy>", restore_grab, add="+")

        self.author_var = tk.StringVar()
        self.email_var = tk.StringVar()
        self.category_var = tk.StringVar(value=FEEDBACK_CATEGORIES[0])
        self._build()

    def _build(self) -> None:
        content = ttk.Frame(self.dialog, padding=24)
        content.pack(fill="both", expand=True)

        actions = ttk.Frame(content)
        actions.pack(side="bottom", fill="x", pady=(14, 0))
        ttk.Button(actions, text="Anuluj", command=self.dialog.destroy).pack(side="right")
        self.send_button = ttk.Button(
            actions,
            text="Zapisz",
            style="Primary.TButton",
            command=self.submit,
        )
        self.send_button.pack(side="right", padx=(0, 8))

        scroll_area = ttk.Frame(content)
        scroll_area.pack(fill="both", expand=True)
        self.form_canvas = tk.Canvas(
            scroll_area, background=_app_color(self.app, BACKGROUND), highlightthickness=0
        )
        form_scrollbar = ttk.Scrollbar(
            scroll_area, orient="vertical", command=self.form_canvas.yview
        )
        self.form_canvas.configure(yscrollcommand=form_scrollbar.set)
        form_scrollbar.pack(side="right", fill="y")
        self.form_canvas.pack(side="left", fill="both", expand=True)
        body = ttk.Frame(self.form_canvas)
        body_window = self.form_canvas.create_window((0, 0), window=body, anchor="nw")
        body.bind(
            "<Configure>",
            lambda _event: self.form_canvas.configure(scrollregion=self.form_canvas.bbox("all")),
        )

        ttk.Label(body, text="Przekaż feedback", style="Title.TLabel").pack(anchor="w")
        description = ttk.Label(
            body,
            text=(
                "Zgłoszenie zostanie zapisane lokalnie w pliku Excel. "
                "Zbiorczą bazę można wysłać z menu głównego."
            ),
            style="Subtitle.TLabel",
            justify="left",
        )
        description.pack(anchor="w", pady=(3, 14))

        form = ttk.Frame(body, style="Card.TFrame", padding=18)
        form.pack(fill="both", expand=True)
        ttk.Label(form, text="Imię i nazwisko *", style="Card.TLabel").grid(
            row=0, column=0, sticky="w", pady=(0, 5)
        )
        self.author_entry = ttk.Entry(form, textvariable=self.author_var)
        self.author_entry.grid(row=1, column=0, sticky="ew", pady=(0, 12))
        ttk.Label(form, text="E-mail do kontaktu (opcjonalnie)", style="Card.TLabel").grid(
            row=2, column=0, sticky="w", pady=(0, 5)
        )
        ttk.Entry(form, textvariable=self.email_var).grid(
            row=3, column=0, sticky="ew", pady=(0, 12)
        )
        ttk.Label(form, text="Rodzaj zgłoszenia", style="Card.TLabel").grid(
            row=4, column=0, sticky="w", pady=(0, 5)
        )
        ttk.Combobox(
            form,
            textvariable=self.category_var,
            values=FEEDBACK_CATEGORIES,
            state="readonly",
        ).grid(row=5, column=0, sticky="ew", pady=(0, 12))
        ttk.Label(form, text="Opis *", style="Card.TLabel").grid(
            row=6, column=0, sticky="w", pady=(0, 5)
        )
        message_frame = ttk.Frame(form, style="Card.TFrame")
        message_frame.grid(row=7, column=0, sticky="nsew")
        self.message_text = tk.Text(
            message_frame,
            height=8,
            wrap="word",
            undo=True,
            background=_app_color(self.app, WHITE),
            foreground=_app_color(self.app, INK),
            insertbackground=_app_color(self.app, INK),
            highlightthickness=1,
            highlightbackground=_app_color(self.app, BORDER),
            highlightcolor=_app_color(self.app, ACCENT),
            relief="flat",
            padx=8,
            pady=8,
        )
        scrollbar = ttk.Scrollbar(message_frame, command=self.message_text.yview)
        self.message_text.configure(yscrollcommand=scrollbar.set)
        self.message_text.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        email_hint = ttk.Label(
            form,
            text="E-mail autora zostanie zapisany jako dane kontaktowe.",
            style="CardMuted.TLabel",
        )
        email_hint.grid(row=8, column=0, sticky="w", pady=(8, 0))
        form.columnconfigure(0, weight=1)
        form.rowconfigure(7, weight=1)

        def resize_form(event: tk.Event) -> None:
            self.form_canvas.itemconfigure(body_window, width=event.width)
            description.configure(wraplength=max(1, event.width))
            email_hint.configure(wraplength=max(1, event.width - 36))

        self.form_canvas.bind("<Configure>", resize_form)
        self.author_entry.focus_set()
        self.dialog.bind("<Escape>", lambda event: event.widget.destroy())

    def submit(self) -> None:
        author = self.author_var.get().strip()
        email = self.email_var.get().strip()
        category = self.category_var.get().strip()
        message = self.message_text.get("1.0", "end-1c").strip()
        if not author:
            messagebox.showerror(
                "Feedback",
                "Wpisz imię i nazwisko.",
                parent=self.dialog,
            )
            return
        if email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            messagebox.showerror(
                "Feedback",
                "Podaj poprawny adres e-mail albo pozostaw pole puste.",
                parent=self.dialog,
            )
            return
        if not message:
            messagebox.showerror(
                "Feedback",
                "Wpisz opis zgłoszenia.",
                parent=self.dialog,
            )
            return
        if len(message) > MAX_FEEDBACK_LENGTH:
            messagebox.showerror(
                "Feedback",
                f"Opis nie może przekraczać {MAX_FEEDBACK_LENGTH} znaków.",
                parent=self.dialog,
            )
            return

        try:
            self.feedback_workbook.append(
                author,
                email,
                category,
                message,
                panel=self.panel,
            )
        except (OSError, ValueError) as error:
            messagebox.showerror(
                "Nie udało się zapisać feedbacku",
                str(error),
                parent=self.dialog,
            )
            return

        messagebox.showinfo(
            "Feedback zapisany",
            f"Zgłoszenie zapisano w pliku Excel:\n{self.feedback_workbook.path}",
            parent=self.dialog,
        )
        self.dialog.destroy()
