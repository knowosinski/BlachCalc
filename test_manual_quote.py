import csv
import json
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import pymupdf
from openpyxl import load_workbook

from exports import export_estimate_csv, export_estimate_pdf, export_estimate_xlsx
from manual_quote import MANUAL_COLUMNS, manual_amounts, prepare_manual_quote
from manual_quote_ui import ManualQuoteDialog
from storage import DEFAULT_SETTINGS, Storage
from ui_harness import SharedAppTestCase


def manual_data() -> dict:
    return {
        "labels": {**MANUAL_COLUMNS, "average_hole": "Wielkość otworów"},
        "rows": [
            {
                "element_name": "Detal A", "quantity": "10", "material": "S355", "thickness": "5",
                "measure_kind": "area", "measure": "2,5", "average_size": "100 x 200 mm",
                "average_hole": "12 mm", "sheet_amount": "3", "sheet_price": "45",
                "burn_time": "1:23:00", "hourly_price": "500", "burn_cost": "77",
                "net": "100", "vat": "23",
            },
            {
                "element_name": "Detal B", "quantity": "2", "material": "Stal", "thickness": "2",
                "measure_kind": "weight", "measure": "4", "average_size": "", "average_hole": "",
                "sheet_amount": "", "sheet_price": "", "burn_time": "", "hourly_price": "",
                "burn_cost": "", "net": "10", "vat": "8",
            },
        ],
        "net": "999,99", "vat": "23", "assumptions": "Dostawa w osobnym terminie",
    }


class ManualQuoteTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.storage = Storage(Path(self.directory.name) / "manual.sqlite3")
        self.user_id, _ = self.storage.get_desktop_user()

    def save(self, data: dict, estimate_id: int | None = None) -> dict:
        estimate_id = self.storage.save_estimate(
            self.user_id,
            {"customer_name": "Firma", "order_number": "R-123", "manual_data": json.dumps(data)},
            [],
            estimate_id,
        )
        return self.storage.get_estimate(self.user_id, estimate_id)

    def test_rounding_validation_and_independent_totals_survive_edit(self) -> None:
        self.assertEqual(tuple(map(str, manual_amounts("0,05", "10"))), ("0.05", "0.01", "0.06"))
        with self.assertRaises(ValueError):
            manual_amounts("100", "101")
        data = manual_data()
        estimate = self.save(data)
        self.assertEqual(estimate["header"]["net_total"], "999.99")
        self.assertEqual(estimate["header"]["vat_amount"], "230.00")
        self.assertEqual(estimate["header"]["gross_total"], "1229.99")
        self.assertEqual(estimate["items"][0]["line_gross"], "123.00")
        data["rows"][0]["sheet_price"] = "9999"
        data["labels"]["measure"] = "Moja jednostka"
        edited = self.save(data, estimate["header"]["id"])
        self.assertEqual(edited["items"][0]["line_gross"], "123.00")
        self.assertEqual(json.loads(edited["header"]["manual_data"])["labels"]["measure"], "Moja jednostka")
        self.assertEqual(len(self.storage.list_estimates(self.user_id)), 1)

    def test_invalid_manual_rows_do_not_create_estimates(self) -> None:
        data = manual_data()
        data["rows"][0]["measure_kind"] = "invalid"
        with self.assertRaises(ValueError):
            self.save(data)
        self.assertEqual(self.storage.list_estimates(self.user_id), [])
        data["rows"][0]["measure_kind"] = "area"
        data["rows"][0]["net"] = "-1"
        with self.assertRaises(ValueError):
            prepare_manual_quote(json.dumps(data))

    def test_office_and_client_exports_use_manual_values_without_leaking_costs(self) -> None:
        data = manual_data()
        data["labels"]["average_hole"] = "=Niebezpieczny podpis"
        estimate = self.save(data)
        texts = {}
        for kind in ("office", "offer", "both"):
            output = BytesIO()
            export_estimate_pdf(estimate, DEFAULT_SETTINGS, output, kind)
            with pymupdf.open(stream=output.getvalue(), filetype="pdf") as document:
                texts[kind] = " ".join(page.get_text() for page in document)
        self.assertIn("2,5 m²", texts["office"])
        self.assertIn("4 kg", texts["office"])
        self.assertIn("1:23:00", texts["office"])
        self.assertIn("Dostawa w osobnym terminie", texts["office"])
        self.assertIn("1 229,99", texts["offer"])
        self.assertIn("Detal A", texts["offer"])
        self.assertIn("2,5 m²", texts["offer"])
        self.assertNotIn("Dostawa w osobnym terminie", texts["offer"])
        self.assertNotIn("1:23:00", texts["offer"])
        self.assertIn("Dostawa w osobnym terminie", texts["both"])

        csv_path = Path(self.directory.name) / "quote.csv"
        xlsx_path = Path(self.directory.name) / "quote.xlsx"
        export_estimate_csv(estimate, csv_path)
        export_estimate_xlsx(estimate, xlsx_path, document_kind="office")
        with csv_path.open(encoding="utf-8-sig", newline="") as file:
            csv_rows = list(csv.reader(file, delimiter=";"))
        self.assertIn("'=Niebezpieczny podpis", csv_rows[0])
        self.assertIn("Dostawa w osobnym terminie", csv_rows[1])
        sheet = load_workbook(xlsx_path).active
        headers = [cell.value for cell in sheet[1]]
        self.assertIn("'=Niebezpieczny podpis", headers)
        self.assertEqual(sheet.cell(2, headers.index("Netto") + 1).value, 100)
        self.assertEqual(sheet.cell(2, headers.index("Brutto") + 1).value, 123)
        self.assertEqual(sheet.cell(2, headers.index("Waluta") + 1).value, "PLN")
        export_estimate_xlsx(estimate, xlsx_path, document_kind="offer")
        sheet = load_workbook(xlsx_path).active
        self.assertNotIn("Założenia", [cell.value for cell in sheet[1]])

    def test_long_manual_values_can_split_across_office_pdf_pages(self) -> None:
        data = manual_data()
        data["labels"]["average_size"] = "S" * 100
        data["rows"][0]["average_size"] = "A" * 200
        estimate = self.save(data)
        output = BytesIO()
        export_estimate_pdf(
            estimate, {**DEFAULT_SETTINGS, "office_font_scale_percent": "200"}, output, "office",
        )
        with pymupdf.open(stream=output.getvalue(), filetype="pdf") as document:
            self.assertGreaterEqual(document.page_count, 1)

    def test_manual_packaging_named_item_is_not_reinterpreted(self) -> None:
        data = manual_data()
        data["rows"][0]["element_name"] = "Opakowanie: Paleta A"
        data["rows"][0]["material"] = "Opakowanie"
        estimate = self.save(data)
        output = BytesIO()
        export_estimate_pdf(estimate, DEFAULT_SETTINGS, output, "office")
        with pymupdf.open(stream=output.getvalue(), filetype="pdf") as document:
            text = " ".join(page.get_text() for page in document)
        self.assertIn("Opakowanie: Paleta A", text)
        self.assertNotIn("Sposób pakowania", text)


class ManualQuoteUiTests(SharedAppTestCase):
    def test_manual_quote_save_history_edit_and_settings_refresh(self) -> None:
        dialog = ManualQuoteDialog(self.view)
        dialog.customer.set("Firma")
        dialog.order.set("R-321")
        dialog.total_net.set("700")
        dialog.total_vat.set("23")
        dialog.labels["measure"].set("Mój zakres")
        dialog.fields["element_name"].set("Detal")
        dialog.fields["quantity"].set("3")
        dialog.fields["measure"].set("8")
        dialog.measure_kind.set("weight")
        dialog.fields["burn_cost"].set("123")
        dialog.fields["net"].set("200")
        dialog.fields["vat"].set("8")
        dialog.assumptions.insert("1.0", "Założenie biura")
        with patch("manual_quote_ui.messagebox.showerror") as error:
            dialog._save()
        error.assert_not_called()
        estimate = self.view.summary_estimate
        self.assertEqual(estimate["header"]["gross_total"], "861.00")
        self.assertEqual(estimate["items"][0]["line_gross"], "216.00")
        self.view._refresh_summary_estimate_from_settings()
        self.assertEqual(self.view.summary_estimate["items"][0]["line_gross"], "216.00")
        with patch("dashboard_quote.ManualQuoteDialog") as editor:
            self.view._return_to_estimate_edit()
            editor.assert_called_once_with(self.view, estimate)
        self.view.refresh_history()
        self.view.history_tree.selection_set(str(estimate["header"]["id"]))
        with patch("dashboard_quote.ManualQuoteDialog") as editor:
            self.view.load_selected_estimate()
            editor.assert_called_once()
            loaded = editor.call_args.args[1]
            self.assertEqual(json.loads(loaded["header"]["manual_data"])["labels"]["measure"], "Mój zakres")
        dialog = ManualQuoteDialog(self.view, loaded)
        dialog.tree.selection_set("0")
        dialog._edit_row()
        dialog.fields["burn_cost"].set("999")
        with patch("manual_quote_ui.messagebox.showerror") as error:
            dialog._save()
        error.assert_not_called()
        updated = self.view.summary_estimate
        self.assertEqual(updated["header"]["id"], estimate["header"]["id"])
        self.assertEqual(updated["items"][0]["line_gross"], "216.00")
        self.assertEqual(json.loads(updated["header"]["manual_data"])["rows"][0]["burn_cost"], "999")

    def test_delivery_note_keeps_manual_packaging_named_items(self) -> None:
        data = manual_data()
        data["rows"][0]["element_name"] = "Opakowanie: Paleta A"
        data["rows"][0]["material"] = "Opakowanie"
        estimate_id = self.storage.save_estimate(
            self.user_id,
            {"customer_name": "Firma", "order_number": "R-456", "manual_data": json.dumps(data)},
            [],
        )
        self.view._open_delivery_note(self.storage.get_estimate(self.user_id, estimate_id))
        self.assertEqual(len(self.view.delivery_note_rows), 2)
        self.assertEqual(self.view.issued_packages_text.get("1.0", "end-1c"), "")
