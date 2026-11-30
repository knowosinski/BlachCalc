import json
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from calculator import MAX_CALCULATION_TOTAL, parse_decimal


MANUAL_COLUMNS = {
    "element_name": "Element",
    "quantity": "Ilość sztuk",
    "material": "Materiał",
    "thickness": "Grubość (mm)",
    "measure": "Masa / powierzchnia",
    "average_size": "Średnia wielkość elementu",
    "average_hole": "Średnia wielkość otworów",
    "sheet_amount": "Ilość blachy",
    "sheet_price": "Cena blachy / m²",
    "burn_time": "Czas palenia",
    "hourly_price": "Cena / godz. palenia",
    "burn_cost": "Cena aktualnego palenia",
    "net": "Netto",
    "vat": "VAT (%)",
    "gross": "Brutto",
}


def manual_amounts(net_text: str, vat_text: str) -> tuple[Decimal, Decimal, Decimal]:
    net = parse_decimal(net_text, "Netto")
    vat = parse_decimal(vat_text, "VAT (%)")
    if net < 0 or not Decimal(0) <= vat <= Decimal(100):
        raise ValueError("Netto musi być nieujemne, a VAT musi mieścić się w zakresie 0–100%.")
    net = net.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    vat_amount = (net * vat / 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    gross = net + vat_amount
    if gross > MAX_CALCULATION_TOTAL:
        raise ValueError("Wartość brutto nie może przekraczać 1 000 000 000 000.")
    return net, vat_amount, gross


def prepare_manual_quote(raw: str) -> tuple[dict[str, Any], list[dict[str, Any]], tuple[Decimal, Decimal, Decimal]]:
    try:
        data = json.loads(raw)
    except (TypeError, ValueError) as error:
        raise ValueError("Nie można odczytać danych ręcznej wyceny.") from error
    if not isinstance(data, dict):
        raise ValueError("Nieprawidłowe dane ręcznej wyceny.")
    labels = data.get("labels")
    rows = data.get("rows")
    if not isinstance(labels, dict) or not isinstance(rows, list) or not 1 <= len(rows) <= 500:
        raise ValueError("Ręczna wycena musi zawierać od 1 do 500 pozycji i podpisy kolumn.")
    for key in MANUAL_COLUMNS:
        value = labels.get(key)
        if not isinstance(value, str) or not value.strip() or len(value) > 100:
            raise ValueError("Podpis każdej kolumny musi mieć od 1 do 100 znaków.")
    assumptions = data.get("assumptions", "")
    if not isinstance(assumptions, str) or len(assumptions) > 10000:
        raise ValueError("Założenia mogą mieć maksymalnie 10 000 znaków.")
    version = data.get("version", "both")
    if version not in {"office", "client", "both"}:
        raise ValueError("Wersja wyceny musi być 'office', 'client' lub 'both'.")
    total = manual_amounts(str(data.get("net", "")), str(data.get("vat", "")))
    items = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Nieprawidłowa pozycja ręcznej wyceny.")
        for key in MANUAL_COLUMNS:
            if key == "gross":
                continue
            value = row.get(key, "")
            if not isinstance(value, str) or len(value) > 200:
                raise ValueError(f"Pole {labels[key]} może mieć maksymalnie 200 znaków.")
        if not row.get("element_name", "").strip():
            raise ValueError("Podaj nazwę każdej pozycji.")
        try:
            quantity = int(row.get("quantity", ""))
        except ValueError as error:
            raise ValueError("Ilość musi być dodatnią liczbą całkowitą.") from error
        if not 1 <= quantity <= 1_000_000:
            raise ValueError("Ilość musi mieścić się w zakresie od 1 do 1 000 000.")
        if row.get("measure_kind") not in {"weight", "area"}:
            raise ValueError("Wybierz masę albo powierzchnię pozycji.")
        for key in ("measure", "sheet_amount", "sheet_price", "hourly_price", "burn_cost"):
            if row.get(key, "").strip() and parse_decimal(row[key], labels[key]) < 0:
                raise ValueError(f"Pole {labels[key]} nie może być ujemne.")
        net, vat_amount, gross = manual_amounts(row.get("net", ""), row.get("vat", ""))
        items.append({
            "element_name": row["element_name"].strip(),
            "material": row.get("material", ""),
            "thickness_mm": row.get("thickness", ""),
            "calculation_mode": "whole_order",
            "quantity": quantity,
            "price_per_kg": "0",
            "used_weight_kg": "0",
            "duration_seconds": 0,
            "burning_rate_per_hour": "0",
            "vat_percent": row["vat"].replace(",", "."),
            "material_cost": "0",
            "burning_cost": "0",
            "unit_net": str(net),
            "unit_vat": str(vat_amount),
            "unit_gross": str(gross),
            "line_net": str(net),
            "line_vat": str(vat_amount),
            "line_gross": str(gross),
        })
    return data, items, total


def manual_quote_data(estimate: dict[str, Any]) -> dict[str, Any] | None:
    raw = estimate["header"].get("manual_data", "")
    if not raw:
        return None
    data, _, _ = prepare_manual_quote(raw)
    return data


def manual_row_values(row: dict[str, str], currency: str) -> dict[str, str]:
    net, _, gross = manual_amounts(row["net"], row["vat"])
    from quote_domain import format_currency

    values = dict(row)
    measure = row.get("measure", "").strip()
    values["measure"] = f"{measure} {'kg' if row['measure_kind'] == 'weight' else 'm²'}" if measure else ""
    values["net"] = format_currency(net, currency)
    values["gross"] = format_currency(gross, currency)
    values["vat"] = f"{row['vat']}%"
    return values
