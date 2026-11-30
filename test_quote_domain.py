import unittest
from decimal import Decimal
from types import MappingProxyType

from quote_domain import (
    CALCULATION_MODES,
    apply_item_batch_share,
    build_packaging_item,
    calculate_item_amounts,
    calculate_item_line_amounts,
    format_pln,
    is_packaging_item,
    is_pending_full_batch,
    item_geometry_parts,
    line_totals,
    packaging_option_from_item,
    parse_hole_diameters,
    recalculate_estimate_for_settings,
    split_full_batch,
)


class QuoteDomainTests(unittest.TestCase):
    def test_area_full_batch_preserves_small_areas_and_recalculates(self) -> None:
        items = [{
            "material_basis": "m2", "calculation_mode": "full_batch",
            "quantity": 1, "used_weight_kg": "0", "used_area_m2": "0",
            "price_per_kg": "0", "price_per_m2": "1000",
            "burning_rate_per_hour": "0", "vat_percent": "23",
        } for _ in range(2)]
        shares = split_full_batch(items, Decimal("0.0002"), 60)
        self.assertEqual([share[0] for share in shares], [Decimal("0.0001"), Decimal("0.0001")])
        updated = apply_item_batch_share(items[0], *shares[0])
        self.assertEqual(updated["material_cost"], "0.10")
        self.assertEqual(updated["used_weight_kg"], "0")
        self.assertFalse(is_pending_full_batch(updated))

    def test_formats_amounts_using_polish_currency_conventions(self) -> None:
        self.assertEqual(format_pln("1234567.8"), "1 234 567,80 zł")

    def test_line_totals_use_quantity_for_per_piece_items(self) -> None:
        self.assertEqual(
            line_totals(
                {
                    "quantity": 3,
                    "unit_net": "10.00",
                    "unit_vat": "2.30",
                    "calculation_mode": "per_piece",
                }
            ),
            (Decimal("30.00"), Decimal("6.90"), Decimal("36.90")),
        )

    def test_bending_fee_is_three_net_zloty_per_bend_and_piece(self) -> None:
        from calculator import calculate_quote

        quote = calculate_quote(
            Decimal("10"),
            Decimal("2"),
            0,
            Decimal("0"),
            Decimal("23"),
        )
        amounts = calculate_item_amounts(quote, 2, 3, "per_piece", Decimal("23"))
        self.assertEqual(amounts["bending_cost"], Decimal("18.00"))
        self.assertEqual(amounts["unit_net"], Decimal("26.00"))
        self.assertEqual(amounts["unit_vat"], Decimal("5.98"))
        self.assertEqual(amounts["line_net"], Decimal("78.00"))
        self.assertEqual(amounts["line_vat"], Decimal("17.94"))
        self.assertEqual(amounts["line_gross"], Decimal("95.94"))

    def test_bending_fee_is_multiplied_by_quantity_for_batch_modes(self) -> None:
        from calculator import calculate_quote

        quote = calculate_quote(
            Decimal("10"),
            Decimal("2"),
            0,
            Decimal("0"),
            Decimal("23"),
        )
        for mode in ("whole_order", "full_batch"):
            with self.subTest(mode=mode):
                amounts = calculate_item_amounts(quote, 2, 3, mode, Decimal("23"))
                self.assertEqual(amounts["bending_cost"], Decimal("18.00"))
                self.assertEqual(amounts["line_net"], Decimal("38.00"))
                self.assertEqual(amounts["line_vat"], Decimal("8.74"))
                self.assertEqual(amounts["line_gross"], Decimal("46.74"))

    def test_line_totals_keep_whole_order_cost_fixed(self) -> None:
        self.assertEqual(
            line_totals(
                {
                    "quantity": 12,
                    "unit_net": "10.00",
                    "unit_vat": "2.30",
                    "calculation_mode": "whole_order",
                }
            ),
            (Decimal("10.00"), Decimal("2.30"), Decimal("12.30")),
        )

    def test_line_totals_reject_unknown_mode_and_invalid_quantity(self) -> None:
        with self.assertRaises(ValueError):
            calculate_item_line_amounts(
                Decimal("10"),
                Decimal("2.3"),
                Decimal("12.3"),
                quantity=1,
                calculation_mode="unexpected",
            )
        with self.assertRaises(ValueError):
            calculate_item_line_amounts(
                Decimal("10"),
                Decimal("2.3"),
                Decimal("12.3"),
                quantity=0,
                calculation_mode="per_piece",
            )

    def test_line_totals_report_missing_or_invalid_amount_fields(self) -> None:
        with self.assertRaisesRegex(ValueError, "nieprawidłowe kwoty"):
            line_totals({"quantity": 1, "unit_net": "invalid"})
        with self.assertRaisesRegex(ValueError, "nieprawidłowe kwoty"):
            line_totals(
                {
                    "quantity": 1,
                    "unit_net": "NaN",
                    "unit_vat": "2.30",
                }
            )

    def test_format_pln_handles_zero_negative_and_decimal_inputs(self) -> None:
        self.assertEqual(format_pln("0"), "0,00 zł")
        self.assertEqual(format_pln(Decimal("-1234.5")), "-1 234,50 zł")
        self.assertEqual(format_pln(Decimal("999.999")), "1 000,00 zł")
        self.assertEqual(format_pln("1000000000000"), "1 000 000 000 000,00 zł")
        self.assertEqual(format_pln("12"), "12,00 zł")

    def test_format_pln_never_leaves_dot_or_comma_thousand_separators(self) -> None:
        formatted = format_pln("1234567.89")
        self.assertNotIn(".", formatted)
        self.assertNotIn(",,", formatted)
        self.assertEqual(formatted.count(","), 1)

    def test_format_pln_rejects_garbage(self) -> None:
        with self.assertRaises(Exception):
            format_pln("abc")

    def test_line_totals_default_to_per_piece_and_accept_text_quantity(self) -> None:
        self.assertEqual(
            line_totals({"quantity": "4", "unit_net": 2.5, "unit_vat": "0.575"}),
            (Decimal("10.0"), Decimal("2.300"), Decimal("12.300")),
        )

    def test_line_totals_ignore_stored_unit_gross_and_use_net_plus_vat(self) -> None:
        net, vat, gross = line_totals(
            {"quantity": 2, "unit_net": "10", "unit_vat": "2", "unit_gross": "999"}
        )
        self.assertEqual((net, vat, gross), (Decimal("20"), Decimal("4"), Decimal("24")))

    def test_line_totals_do_not_round_so_sum_of_lines_stays_exact(self) -> None:
        net, vat, gross = line_totals({"quantity": 3, "unit_net": "0.333", "unit_vat": "0.077"})
        self.assertEqual(net, Decimal("0.999"))
        self.assertEqual(gross, net + vat)

    def test_line_totals_reject_invalid_quantities(self) -> None:
        base = {"unit_net": "1", "unit_vat": "0"}
        for quantity in (0, -3, "0", "abc", None, "", [], float("nan")):
            with self.subTest(quantity=quantity), self.assertRaises(ValueError):
                line_totals({**base, "quantity": quantity})

    def test_line_totals_reject_missing_keys_and_non_finite_amounts(self) -> None:
        for item in (
            {},
            {"quantity": 1, "unit_vat": "1"},
            {"quantity": 1, "unit_net": "1"},
            {"unit_net": "1", "unit_vat": "1"},
            {"quantity": 1, "unit_net": "Infinity", "unit_vat": "1"},
            {"quantity": 1, "unit_net": "1", "unit_vat": "-Infinity"},
            {"quantity": 1, "unit_net": None, "unit_vat": "1"},
        ):
            with self.subTest(item=item), self.assertRaisesRegex(ValueError, "nieprawidłowe kwoty"):
                line_totals(item)

    def test_line_totals_reject_unknown_calculation_mode(self) -> None:
        with self.assertRaisesRegex(ValueError, "Nieznany sposób"):
            line_totals({"quantity": 1, "unit_net": "1", "unit_vat": "0", "calculation_mode": "PER_PIECE"})

    def test_whole_order_mode_still_requires_positive_quantity(self) -> None:
        with self.assertRaisesRegex(ValueError, "Ilość"):
            calculate_item_line_amounts(
                Decimal("1"), Decimal("0"), Decimal("1"), 0, "whole_order"
            )

    def test_calculate_item_line_amounts_uses_supplied_gross_without_recomputing(self) -> None:
        self.assertEqual(
            calculate_item_line_amounts(Decimal("1"), Decimal("2"), Decimal("50"), 2, "per_piece"),
            (Decimal("2"), Decimal("4"), Decimal("100")),
        )

    def test_calculation_modes_constant_lists_exactly_the_supported_modes(self) -> None:
        self.assertEqual(CALCULATION_MODES, {"per_piece", "whole_order", "full_batch"})

    def test_hole_diameters_are_normalized(self) -> None:
        self.assertEqual(parse_hole_diameters("10, Ø12.50;  8"), "10, 12.5, 8")
        self.assertEqual(parse_hole_diameters(""), "")
        with self.assertRaises(ValueError):
            parse_hole_diameters("abc")
        with self.assertRaises(ValueError):
            parse_hole_diameters("0")

    def test_item_geometry_parts_list_dimensions_and_holes(self) -> None:
        self.assertEqual(
            item_geometry_parts({"dimensions": "200 x 100", "hole_diameters": "10, 12"}),
            ["Wymiary: 200 x 100 mm", "Otwory: Ø10, Ø12"],
        )
        self.assertEqual(item_geometry_parts({}), [])

    def test_full_batch_weight_and_time_are_split_by_quantity_and_sum_exactly(self) -> None:
        items = [{"quantity": 1}, {"quantity": 2}, {"quantity": 3}]
        shares = split_full_batch(items, Decimal("10"), 1000)
        self.assertEqual(sum(weight for weight, _ in shares), Decimal("10"))
        self.assertEqual(sum(seconds for _, seconds in shares), 1000)
        self.assertEqual(shares[0], (Decimal("1.667"), 167))

    def test_full_batch_never_allocates_negative_values_after_rounding(self) -> None:
        items = [{"quantity": 1} for _ in range(6)]
        shares = split_full_batch(items, Decimal("0.004"), 4)
        self.assertEqual(sum(weight for weight, _ in shares), Decimal("0.004"))
        self.assertEqual(sum(seconds for _, seconds in shares), 4)
        self.assertTrue(all(weight >= 0 and seconds >= 0 for weight, seconds in shares))
        self.assertEqual(sorted(seconds for _, seconds in shares), [0, 0, 1, 1, 1, 1])

    def test_full_batch_preserves_input_precision(self) -> None:
        shares = split_full_batch([{"quantity": 1}, {"quantity": 1}], Decimal("0.0001"), 1)
        self.assertEqual(sum(weight for weight, _ in shares), Decimal("0.0001"))
        self.assertEqual([weight for weight, _ in shares], [Decimal("0.00005"), Decimal("0.00005")])

    def test_apply_item_batch_share_prices_full_batch_item_once(self) -> None:
        item = {
            "price_per_kg": "5", "burning_rate_per_hour": "360", "vat_percent": "23",
            "duration_seconds": 0, "used_weight_kg": "0", "quantity": 4, "calculation_mode": "full_batch",
        }
        self.assertTrue(is_pending_full_batch(item))
        priced = apply_item_batch_share(item, Decimal("2"), 3600)
        self.assertFalse(is_pending_full_batch(priced))
        self.assertEqual(priced["material_cost"], "10.00")
        self.assertEqual(priced["line_net"], "370.00")

    def test_line_totals_accept_any_mapping(self) -> None:
        item = MappingProxyType({"quantity": 2, "unit_net": "1.5", "unit_vat": "0.5"})
        self.assertEqual(line_totals(item)[2], Decimal("4.0"))

    def test_bending_price_is_configurable(self) -> None:
        from calculator import calculate_quote

        quote = calculate_quote(Decimal("4.7"), Decimal("1"), 0, Decimal("500"), Decimal("23"))
        amounts = calculate_item_amounts(quote, 2, 3, "per_piece", Decimal("23"), Decimal("5.50"))
        self.assertEqual(amounts["bending_cost"], Decimal("33.00"))
        with self.assertRaises(ValueError):
            calculate_item_amounts(quote, 1, 1, "per_piece", Decimal("23"), Decimal("-1"))

    def test_packaging_item_uses_setting_price_and_is_recognised(self) -> None:
        item = build_packaging_item("pallet_b", Decimal("180"), Decimal("23"))
        self.assertEqual(item["line_net"], "180.00")
        self.assertEqual(item["line_gross"], "221.40")
        self.assertTrue(is_packaging_item(item))
        self.assertEqual(packaging_option_from_item(item), "pallet_b")
        with self.assertRaises(ValueError):
            build_packaging_item("unknown", Decimal("1"), Decimal("23"))

    def test_recalculates_preview_from_settings_without_mutating_saved_estimate(self) -> None:
        from calculator import calculate_quote

        old_quote = calculate_quote(
            Decimal("10"), Decimal("2"), 3600, Decimal("10"), Decimal("23")
        )
        old_amounts = calculate_item_amounts(
            old_quote, 2, 3, "per_piece", Decimal("23"), Decimal("3")
        )
        saved_item = {
            "element_name": "Detal",
            "material": "Stal",
            "calculation_mode": "per_piece",
            "quantity": 3,
            "bending_count": 2,
            "duration_seconds": 3600,
            "used_weight_kg": "2",
            "price_per_kg": "10",
            "burning_rate_per_hour": "10",
            "vat_percent": "23",
            "bending_unit_price": "3",
            "material_cost": str(old_quote.material_cost),
            "burning_cost": str(old_quote.burning_cost),
            **{key: str(value) for key, value in old_amounts.items()},
        }
        saved_estimate = {
            "header": {
                "quote_number": "Q-1",
                "currency": "PLN",
                "net_total": str(old_amounts["line_net"]),
                "vat_amount": str(old_amounts["line_vat"]),
                "gross_total": str(old_amounts["line_gross"]),
            },
            "items": [saved_item],
        }

        recalculated = recalculate_estimate_for_settings(
            saved_estimate,
            {
                "default_currency": "PLN",
                "currency_rates": '{"PLN":"1"}',
                "price_per_kg": "20",
                "burning_rate_per_hour": "36",
                "vat_percent": "8",
                "bending_price": "2",
                "packaging_price_pallet_a": "90",
            },
        )

        item = recalculated["items"][0]
        self.assertEqual(item["price_per_kg"], "20")
        self.assertEqual(item["burning_rate_per_hour"], "36")
        self.assertEqual(item["material_cost"], "40.00")
        self.assertEqual(item["burning_cost"], "36.00")
        self.assertEqual(item["line_net"], "240.00")
        self.assertEqual(item["line_vat"], "19.20")
        self.assertEqual(item["line_gross"], "259.20")
        self.assertEqual(recalculated["header"]["gross_total"], "259.20")
        self.assertEqual(saved_estimate["items"][0]["price_per_kg"], "10")
        self.assertEqual(saved_estimate["header"]["gross_total"], "132.84")

    def test_recalculates_preview_packaging_price_and_vat(self) -> None:
        recalculated = recalculate_estimate_for_settings(
            {
                "header": {"quote_number": "Q-2", "currency": "PLN"},
                "items": [build_packaging_item("carton", Decimal("5"), Decimal("23"))],
            },
            {
                "default_currency": "PLN",
                "currency_rates": '{"PLN":"1"}',
                "price_per_kg": "10",
                "burning_rate_per_hour": "20",
                "vat_percent": "8",
                "bending_price": "3",
                "packaging_price_carton": "12",
            },
        )

        self.assertEqual(recalculated["items"][0]["line_gross"], "12.96")
        self.assertEqual(recalculated["header"]["net_total"], "12.00")
        self.assertEqual(recalculated["header"]["vat_amount"], "0.96")
        self.assertEqual(recalculated["header"]["gross_total"], "12.96")


if __name__ == "__main__":
    unittest.main()
