import json
import sqlite3
import tkinter as tk
from copy import deepcopy
from tkinter import messagebox, ttk
from typing import Any

from manual_quote import MANUAL_COLUMNS, manual_amounts, manual_quote_data, prepare_manual_quote


class ManualQuoteDialog(tk.Toplevel):
    def __init__(self, dashboard: Any, estimate: dict[str, Any] | None = None, copy: bool = False) -> None:
        super().__init__(dashboard)
        self.dashboard = dashboard
        self.title("Wycena ręczna")
        self.transient(dashboard)
        self.geometry(f"{min(1050, self.winfo_screenwidth() - 60)}x{min(850, self.winfo_screenheight() - 80)}")
        self.minsize(min(700, self.winfo_screenwidth() - 40), min(500, self.winfo_screenheight() - 80))
        self.estimate_id = None if copy or estimate is None else int(estimate["header"]["id"])
        header = estimate["header"] if estimate else {}
        self.currency = str(header.get("currency", dashboard.settings.get("default_currency", "PLN")))
        existing = manual_quote_data(estimate) if estimate else None
        self.data = deepcopy(existing) if existing else {
            "labels": dict(MANUAL_COLUMNS), "rows": [], "net": "", "vat": dashboard.settings["vat_percent"],
            "assumptions": "", "version": "both",
        }
        self.labels = {key: tk.StringVar(value=self.data["labels"][key]) for key in MANUAL_COLUMNS}
        self.customer = tk.StringVar(value=header.get("customer_name", ""))
        self.order = tk.StringVar(value="" if copy else header.get("order_number", ""))
        self.total_net = tk.StringVar(value=self.data["net"])
        self.total_vat = tk.StringVar(value=self.data["vat"])
        self.total_gross = tk.StringVar(value="—")
        self.fields = {
            key: tk.StringVar(value="1" if key == "quantity" else dashboard.settings["vat_percent"] if key == "vat" else "")
            for key in MANUAL_COLUMNS if key != "gross"
        }
        self.measure_kind = tk.StringVar(value="area")
        self.editing_index: int | None = None
        self.version_choice = tk.StringVar(value=self.data.get("version", "both"))

        canvas = tk.Canvas(self, highlightthickness=0)
        scroll = ttk.Scrollbar(self, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        body = ttk.Frame(canvas, padding=14)
        window = canvas.create_window((0, 0), window=body, anchor="nw")
        body.bind("<Configure>", lambda _event: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda event: canvas.itemconfigure(window, width=event.width))
        body.columnconfigure(0, weight=1)
        body.columnconfigure(1, weight=1)

        heading = ttk.Frame(body)
        heading.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        ttk.Label(heading, text="Ręczna oferta dla biura", font=("Segoe UI", 13, "bold")).pack(side="left")
        
        # Wybór wersji (biuro/klient)
        version_frame = ttk.Frame(heading)
        version_frame.pack(side="right", padx=(10, 0))
        ttk.Label(version_frame, text="Zapisz dla:").pack(side="left", padx=(0, 8))
        ttk.Radiobutton(version_frame, text="Biura", variable=self.version_choice, value="office").pack(side="left")
        ttk.Radiobutton(version_frame, text="Klienta", variable=self.version_choice, value="client").pack(side="left", padx=4)
        ttk.Radiobutton(version_frame, text="Obie wersje", variable=self.version_choice, value="both").pack(side="left")
        
        ttk.Button(heading, text="Zmień podpisy kolumn", command=self._edit_labels).pack(side="right")
        ttk.Label(body, text="Wpisz gotowe wartości. Program oblicza tylko VAT i brutto; nie przelicza kosztu materiału ani palenia.").grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(0, 8)
        )
        self._entry(body, "Zleceniodawca *", self.customer, 2, 0)
        self._entry(body, "Numer zamówienia *", self.order, 2, 1)

        form = ttk.LabelFrame(body, text="Pozycja — kwoty netto i VAT dotyczą całej pozycji", padding=8)
        form.grid(row=3, column=0, columnspan=2, sticky="ew", pady=8)
        form.columnconfigure(0, weight=1)
        form.columnconfigure(1, weight=1)
        keys = [key for key in MANUAL_COLUMNS if key != "gross"]
        for index, key in enumerate(keys):
            self._entry(form, self.labels[key], self.fields[key], index // 2, index % 2)
        mode = ttk.Frame(form)
        mode.grid(row=(len(keys) + 1) // 2, column=0, columnspan=2, sticky="w", pady=5)
        ttk.Label(mode, text="Jednostka pola masa / powierzchnia:").pack(side="left", padx=(0, 8))
        ttk.Radiobutton(mode, text="Masa (kg)", variable=self.measure_kind, value="weight").pack(side="left")
        ttk.Radiobutton(mode, text="Powierzchnia (m²)", variable=self.measure_kind, value="area").pack(side="left", padx=8)
        actions = ttk.Frame(form)
        actions.grid(row=(len(keys) + 1) // 2 + 1, column=0, columnspan=2, sticky="ew")
        self.item_button = ttk.Button(actions, text="Dodaj pozycję", command=self._commit_row)
        self.item_button.pack(side="left")
        ttk.Button(actions, text="Wyczyść pola pozycji", command=self._discard_row).pack(side="left", padx=8)

        list_frame = ttk.LabelFrame(body, text="Pozycje oferty", padding=8)
        list_frame.grid(row=4, column=0, columnspan=2, sticky="ew", pady=8)
        self.tree = ttk.Treeview(list_frame, columns=("name", "quantity", "net", "gross"), show="headings", height=4)
        for key, title in (("name", "Element"), ("quantity", "Ilość"), ("net", "Netto"), ("gross", "Brutto")):
            self.tree.heading(key, text=title)
            self.tree.column(key, width=130, stretch=True)
        self.tree.pack(fill="x")
        row_actions = ttk.Frame(list_frame)
        row_actions.pack(fill="x", pady=(5, 0))
        ttk.Button(row_actions, text="Edytuj zaznaczoną", command=self._edit_row).pack(side="left")
        ttk.Button(row_actions, text="Usuń zaznaczoną", command=self._delete_row).pack(side="left", padx=8)
        self.tree.bind("<Double-1>", lambda _event: self._edit_row())

        total_frame = ttk.LabelFrame(body, text=f"Cała wycena ({self.currency}) — wartości wpisywane niezależnie od pozycji", padding=8)
        total_frame.grid(row=5, column=0, columnspan=2, sticky="ew", pady=8)
        for column in range(3):
            total_frame.columnconfigure(column, weight=1)
        self._entry(total_frame, "Razem netto *", self.total_net, 0, 0)
        self._entry(total_frame, "VAT (%) *", self.total_vat, 0, 1)
        gross_frame = ttk.Frame(total_frame, padding=4)
        gross_frame.grid(row=0, column=2, sticky="ew")
        ttk.Label(gross_frame, text="Razem brutto (obliczane)").pack(anchor="w")
        ttk.Label(gross_frame, textvariable=self.total_gross).pack(anchor="w")
        self.total_net.trace_add("write", self._update_total)
        self.total_vat.trace_add("write", self._update_total)
        self._update_total()

        assumptions_frame = ttk.LabelFrame(body, text="Dodatkowe założenia — tylko oferta dla biura", padding=8)
        assumptions_frame.grid(row=6, column=0, columnspan=2, sticky="ew", pady=8)
        self.assumptions = tk.Text(assumptions_frame, height=4, wrap="word")
        self.assumptions.pack(fill="x")
        self.assumptions.insert("1.0", self.data.get("assumptions", ""))
        bottom = ttk.Frame(body)
        bottom.grid(row=7, column=0, columnspan=2, sticky="ew", pady=8)
        ttk.Button(bottom, text="Zapisz i pokaż ofertę", style="Primary.TButton", command=self._save).pack(side="right")
        ttk.Button(bottom, text="Anuluj", command=self._cancel).pack(side="right", padx=8)
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self._refresh_rows()
        self.grab_set()

    @staticmethod
    def _entry(parent: tk.Misc, label: str | tk.StringVar, variable: tk.StringVar, row: int, column: int) -> None:
        cell = ttk.Frame(parent, padding=4)
        cell.grid(row=row, column=column, sticky="ew")
        if isinstance(label, tk.StringVar):
            ttk.Label(cell, textvariable=label).pack(anchor="w")
        else:
            ttk.Label(cell, text=label).pack(anchor="w")
        ttk.Entry(cell, textvariable=variable).pack(fill="x")

    def _update_total(self, *_args: str) -> None:
        try:
            _, _, gross = manual_amounts(self.total_net.get(), self.total_vat.get())
        except ValueError:
            self.total_gross.set("—")
        else:
            self.total_gross.set(f"{gross:.2f} {self.currency}")

    def _edit_labels(self) -> None:
        dialog = tk.Toplevel(self)
        dialog.title("Podpisy kolumn")
        dialog.transient(self)
        dialog.geometry(f"{min(650, self.winfo_screenwidth() - 40)}x{min(730, self.winfo_screenheight() - 80)}")
        canvas = tk.Canvas(dialog, highlightthickness=0)
        scroll = ttk.Scrollbar(dialog, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        canvas.pack(fill="both", expand=True)
        body = ttk.Frame(canvas, padding=10)
        window = canvas.create_window((0, 0), window=body, anchor="nw")
        body.bind("<Configure>", lambda _event: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda event: canvas.itemconfigure(window, width=event.width))
        variables = {key: tk.StringVar(value=value.get()) for key, value in self.labels.items()}
        for index, (key, default_label) in enumerate(MANUAL_COLUMNS.items()):
            ttk.Label(body, text=default_label, width=30).grid(row=index, column=0, sticky="w", pady=2)
            ttk.Entry(body, textvariable=variables[key]).grid(row=index, column=1, sticky="ew", pady=2)
        body.columnconfigure(1, weight=1)

        def apply() -> None:
            if any(not variable.get().strip() or len(variable.get()) > 100 for variable in variables.values()):
                messagebox.showerror("Podpisy", "Każdy podpis musi mieć od 1 do 100 znaków.", parent=dialog)
                return
            for key, variable in variables.items():
                self.labels[key].set(variable.get().strip())
            dialog.destroy()

        ttk.Button(body, text="Zastosuj", command=apply).grid(row=len(variables), column=1, sticky="e", pady=10)
        dialog.grab_set()
        self.wait_window(dialog)
        self.grab_set()

    def _current_row(self) -> dict[str, str]:
        return {**{key: variable.get().strip() for key, variable in self.fields.items()}, "measure_kind": self.measure_kind.get()}

    def _has_pending_row(self) -> bool:
        current = self._current_row()
        if self.editing_index is not None:
            return current != self.data["rows"][self.editing_index]
        return any(
            value != ("1" if key == "quantity" else self.dashboard.settings["vat_percent"] if key == "vat" else "area" if key == "measure_kind" else "")
            for key, value in current.items()
        )

    def _discard_row(self) -> None:
        if self._has_pending_row() and not messagebox.askyesno(
            "Pozycja", "Odrzucić niezapisane zmiany pozycji?", parent=self
        ):
            return
        self._clear_row()

    def _commit_row(self) -> bool:
        row = self._current_row()
        test = {
            "labels": {key: value.get() for key, value in self.labels.items()},
            "rows": [row], "net": "0", "vat": "0", "assumptions": "",
        }
        try:
            prepare_manual_quote(json.dumps(test, ensure_ascii=False))
        except ValueError as error:
            messagebox.showerror("Sprawdź pozycję", str(error), parent=self)
            return False
        if self.editing_index is None:
            self.data["rows"].append(row)
        else:
            self.data["rows"][self.editing_index] = row
        self._clear_row()
        self._refresh_rows()
        return True

    def _clear_row(self) -> None:
        for key, variable in self.fields.items():
            variable.set("1" if key == "quantity" else self.dashboard.settings["vat_percent"] if key == "vat" else "")
        self.measure_kind.set("area")
        self.editing_index = None
        self.item_button.configure(text="Dodaj pozycję")

    def _refresh_rows(self) -> None:
        self.tree.delete(*self.tree.get_children())
        for index, row in enumerate(self.data["rows"]):
            net, _, gross = manual_amounts(row["net"], row["vat"])
            self.tree.insert("", "end", iid=str(index), values=(row["element_name"], row["quantity"], str(net), str(gross)))

    def _edit_row(self) -> None:
        selected = self.tree.selection()
        if not selected:
            messagebox.showinfo("Pozycja", "Zaznacz pozycję do edycji.", parent=self)
            return
        if self._has_pending_row() and not messagebox.askyesno(
            "Edycja pozycji", "Zastąpić niewpisane do listy zmiany w formularzu?", parent=self
        ):
            return
        self.editing_index = int(selected[0])
        row = self.data["rows"][self.editing_index]
        for key, variable in self.fields.items():
            variable.set(row.get(key, ""))
        self.measure_kind.set(row["measure_kind"])
        self.item_button.configure(text="Zapisz pozycję")

    def _delete_row(self) -> None:
        selected = self.tree.selection()
        if not selected:
            messagebox.showinfo("Pozycja", "Zaznacz pozycję do usunięcia.", parent=self)
            return
        question = "Usunąć zaznaczoną pozycję?"
        if self._has_pending_row():
            question += " Niezapisane zmiany formularza zostaną odrzucone."
        if not messagebox.askyesno("Usuń pozycję", question, parent=self):
            return
        del self.data["rows"][int(selected[0])]
        self._clear_row()
        self._refresh_rows()

    def _save(self) -> None:
        if self._has_pending_row() or self.editing_index is not None:
            if not self._commit_row():
                return
        customer = self.customer.get().strip()
        order = self.order.get().strip()
        if not customer or not order:
            messagebox.showerror("Dane zamówienia", "Podaj zleceniodawcę i numer zamówienia.", parent=self)
            return
        self.data.update({
            "labels": {key: variable.get().strip() for key, variable in self.labels.items()},
            "net": self.total_net.get().strip(),
            "vat": self.total_vat.get().strip(),
            "assumptions": self.assumptions.get("1.0", "end-1c").strip(),
            "version": self.version_choice.get(),
        })
        raw = json.dumps(self.data, ensure_ascii=False)
        try:
            prepare_manual_quote(raw)
            dashboard = self.dashboard
            existing_customer = next(
                (row for row in dashboard.storage.list_customers(dashboard.user_id) if row["name"].casefold() == customer.casefold()),
                None,
            )
            if existing_customer is None:
                dashboard.storage.save_customer(dashboard.user_id, {"name": customer})
            estimate_id = dashboard.storage.save_estimate(
                dashboard.user_id,
                {"customer_name": customer, "order_number": order, "currency": self.currency, "manual_data": raw},
                [], self.estimate_id,
            )
            estimate = dashboard.storage.get_estimate(dashboard.user_id, estimate_id)
        except (ValueError, sqlite3.Error) as error:
            messagebox.showerror("Nie udało się zapisać wyceny", str(error), parent=self)
            return
        if estimate is None:
            messagebox.showerror("Wycena", "Zapisano wycenę, ale nie można jej odczytać z bazy.", parent=self)
            return
        dashboard.refresh_history()
        dashboard.refresh_customers()
        self.destroy()
        dashboard._show_estimate_summary(estimate)

    def _cancel(self) -> None:
        if messagebox.askyesno("Wycena ręczna", "Zamknąć edytor? Niezapisane zmiany zostaną utracone.", parent=self):
            self.destroy()
