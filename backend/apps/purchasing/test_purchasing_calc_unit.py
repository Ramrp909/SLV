"""Unit tests for apps/purchasing/calc.py (T-401).

Pure logic, no database. GST rates (5, 12, 18) and all amounts are illustrative
test data only and must never be treated as verified shop rates.

Covers blueprint 6.10 (Purchases): per-line taxable value, GST, CGST/SGST or
IGST, recoverable vs non-recoverable GST, inventory cost total and per unit,
and line total including GST. Rounding is ROUND_HALF_UP to 2 decimals per line.

Per-unit inventory cost is quantised to 4 decimals (q4), matching the stock
engine (Product.avg_buying_price / StockMovement.unit_cost / costing.q4).
"""

from decimal import Decimal

import pytest
from common.errors import GST_RATE_NOT_APPROVED, VALIDATION_ERROR

from apps.purchasing.calc import (
    PurchaseCalcError,
    PurchaseLineResult,
    purchase_line,
    purchase_totals,
)

pytestmark = pytest.mark.unit

RATE_5 = Decimal("5")
RATE_12 = Decimal("12")
RATE_18 = Decimal("18")
APPROVED = frozenset({RATE_5, RATE_12, RATE_18})


def _line(quantity, unit_price, rate=RATE_18, itc_eligible=True, same_state=True):
    return purchase_line(
        Decimal(str(quantity)),
        Decimal(str(unit_price)),
        Decimal(str(rate)),
        itc_eligible,
        same_state,
        APPROVED,
    )


def test_recoverable_gst_18_percent_worked_example():
    # 10 tins at 300 excl. GST, 18%, recoverable ITC -> cost per tin 300.
    result = _line(10, 300, 18, itc_eligible=True, same_state=True)
    assert result == PurchaseLineResult(
        taxable_value=Decimal("3000.00"),
        gst_amount=Decimal("540.00"),
        cgst=Decimal("270.00"),
        sgst=Decimal("270.00"),
        igst=Decimal("0.00"),
        recoverable_gst=Decimal("540.00"),
        non_recoverable_gst=Decimal("0.00"),
        inventory_cost_total=Decimal("3000.00"),
        inventory_cost_per_unit=Decimal("300.0000"),
        line_total=Decimal("3540.00"),
    )


def test_non_recoverable_gst_18_percent_worked_example():
    # 10 tins at 300 excl. GST, 18%, non-recoverable -> cost per tin 354.
    result = _line(10, 300, 18, itc_eligible=False, same_state=True)
    assert result.taxable_value == Decimal("3000.00")
    assert result.gst_amount == Decimal("540.00")
    assert result.recoverable_gst == Decimal("0.00")
    assert result.non_recoverable_gst == Decimal("540.00")
    assert result.inventory_cost_total == Decimal("3540.00")
    assert result.inventory_cost_per_unit == Decimal("354.0000")
    assert result.line_total == Decimal("3540.00")


def test_inventory_costs_300_400_and_354_472():
    # Done criterion: two purchases, recoverable 300/400; non-recoverable 354/472.
    first_rec = _line(10, 300, 18, itc_eligible=True)
    second_rec = _line(10, 400, 18, itc_eligible=True)
    first_non = _line(10, 300, 18, itc_eligible=False)
    second_non = _line(10, 400, 18, itc_eligible=False)

    assert first_rec.inventory_cost_per_unit == Decimal("300.0000")
    assert second_rec.inventory_cost_per_unit == Decimal("400.0000")
    assert first_non.inventory_cost_per_unit == Decimal("354.0000")
    assert second_non.inventory_cost_per_unit == Decimal("472.0000")
    assert first_rec.line_total == Decimal("3540.00")
    assert second_non.line_total == Decimal("4720.00")


def test_cgst_sgst_split_rule_half_up_remainder():
    # gst 63.33 -> cgst = round(31.665) = 31.67, sgst = remainder 31.66.
    result = _line(1, 1266.67, 5, itc_eligible=True, same_state=True)
    assert result.gst_amount == Decimal("63.33")
    assert result.cgst == Decimal("31.67")
    assert result.sgst == Decimal("31.66")
    assert result.cgst + result.sgst == result.gst_amount
    assert result.igst == Decimal("0.00")


def test_igst_different_state():
    # Different state -> IGST carries the whole GST, CGST/SGST are zero.
    result = _line(10, 300, 18, itc_eligible=True, same_state=False)
    assert result.igst == Decimal("540.00")
    assert result.cgst == Decimal("0.00")
    assert result.sgst == Decimal("0.00")
    assert result.recoverable_gst == Decimal("540.00")
    assert result.non_recoverable_gst == Decimal("0.00")


def test_igst_non_recoverable_different_state():
    result = _line(10, 300, 18, itc_eligible=False, same_state=False)
    assert result.igst == Decimal("540.00")
    assert result.non_recoverable_gst == Decimal("540.00")
    assert result.inventory_cost_per_unit == Decimal("354.0000")


def test_mixed_rates_totals():
    lines = [
        _line(10, 300, 18, itc_eligible=True, same_state=True),
        _line(2, 700, 5, itc_eligible=False, same_state=True),
    ]
    totals = purchase_totals(lines)
    assert totals.taxable_value == Decimal("4400.00")
    assert totals.gst_amount == Decimal("610.00")
    assert totals.cgst == Decimal("305.00")
    assert totals.sgst == Decimal("305.00")
    assert totals.igst == Decimal("0.00")
    assert totals.recoverable_gst == Decimal("540.00")
    assert totals.non_recoverable_gst == Decimal("70.00")
    assert totals.inventory_cost_total == Decimal("4470.00")
    assert totals.line_total == Decimal("5010.00")


def test_purchase_totals_empty():
    totals = purchase_totals([])
    for field in (
        "taxable_value",
        "gst_amount",
        "cgst",
        "sgst",
        "igst",
        "recoverable_gst",
        "non_recoverable_gst",
        "inventory_cost_total",
        "inventory_cost_per_unit",
        "line_total",
    ):
        value = getattr(totals, field)
        assert value == Decimal("0.00"), field
        assert value.as_tuple().exponent == -2, field


def test_purchase_totals_igst_lines():
    # Different-state lines: IGST carries the full GST, CGST/SGST are zero.
    lines = [
        _line(10, 300, 18, itc_eligible=True, same_state=False),
        _line(2, 700, 5, itc_eligible=False, same_state=False),
    ]
    totals = purchase_totals(lines)
    assert totals.taxable_value == Decimal("4400.00")
    assert totals.gst_amount == Decimal("610.00")
    assert totals.cgst == Decimal("0.00")
    assert totals.sgst == Decimal("0.00")
    assert totals.igst == Decimal("610.00")
    assert totals.recoverable_gst == Decimal("540.00")
    assert totals.non_recoverable_gst == Decimal("70.00")
    assert totals.inventory_cost_total == Decimal("4470.00")
    assert totals.inventory_cost_per_unit == Decimal("0.00")
    assert totals.inventory_cost_per_unit.as_tuple().exponent == -2
    assert totals.line_total == Decimal("5010.00")


def test_unapproved_rate_raises_centralized_code():
    with pytest.raises(PurchaseCalcError) as cm:
        _line(10, 300, 28, itc_eligible=True)
    assert cm.value.code == GST_RATE_NOT_APPROVED
    assert "gst_rate" in cm.value.fields


def test_scale_equivalent_approved_rate_accepted():
    # Decimal("18") and Decimal("18.00") compare equal and hash equal.
    approved_both = frozenset({Decimal("18"), RATE_5, RATE_12})
    result = purchase_line(
        Decimal("10"), Decimal("300"), Decimal("18.00"), True, True, approved_both
    )
    assert result.gst_amount == Decimal("540.00")


def test_negative_quantity_raises():
    with pytest.raises(PurchaseCalcError) as cm:
        _line(-10, 300, 18)
    assert cm.value.code == VALIDATION_ERROR
    assert "quantity" in cm.value.fields


def test_zero_quantity_raises():
    with pytest.raises(PurchaseCalcError) as cm:
        _line(0, 300, 18)
    assert cm.value.code == VALIDATION_ERROR


def test_negative_unit_price_raises():
    with pytest.raises(PurchaseCalcError) as cm:
        _line(10, -5, 18)
    assert cm.value.code == VALIDATION_ERROR


def test_zero_unit_price_allowed():
    result = _line(10, 0, 18)
    assert result.taxable_value == Decimal("0.00")
    assert result.gst_amount == Decimal("0.00")
    assert result.line_total == Decimal("0.00")
    assert result.inventory_cost_per_unit == Decimal("0.0000")


def test_negative_gst_rate_raises():
    with pytest.raises(PurchaseCalcError) as cm:
        _line(10, 300, -3)
    assert cm.value.code == VALIDATION_ERROR


def test_zero_gst_rate_allowed():
    # Zero rate is a valid approved (nil-rated) scenario when 0 is approved.
    approved_with_zero = frozenset({Decimal("0"), RATE_5, RATE_12, RATE_18})
    result = purchase_line(
        Decimal("10"), Decimal("300"), Decimal("0"), True, True, approved_with_zero
    )
    assert result.taxable_value == Decimal("3000.00")
    assert result.gst_amount == Decimal("0.00")
    assert result.cgst == Decimal("0.00")
    assert result.sgst == Decimal("0.00")
    assert result.igst == Decimal("0.00")
    assert result.line_total == Decimal("3000.00")
    assert result.inventory_cost_per_unit == Decimal("300.0000")


def test_nan_input_raises():
    nan = Decimal("NaN")
    with pytest.raises(PurchaseCalcError) as cm:
        purchase_line(nan, Decimal("300"), Decimal("18"), True, True, APPROVED)
    assert cm.value.code == VALIDATION_ERROR


def test_infinity_input_raises():
    inf = Decimal("Infinity")
    with pytest.raises(PurchaseCalcError) as cm:
        purchase_line(Decimal("10"), inf, Decimal("18"), True, True, APPROVED)
    assert cm.value.code == VALIDATION_ERROR


def test_negative_infinity_rate_raises():
    ninf = Decimal("-Infinity")
    with pytest.raises(PurchaseCalcError) as cm:
        purchase_line(Decimal("10"), Decimal("300"), ninf, True, True, APPROVED)
    assert cm.value.code == VALIDATION_ERROR


def test_no_float_inputs():
    # D() rejects floats anywhere in the calculation inputs.
    with pytest.raises(TypeError):
        purchase_line(Decimal("10"), 300.5, Decimal("18"), True, True, APPROVED)
    with pytest.raises(TypeError):
        purchase_line(10.5, Decimal("300"), Decimal("18"), True, True, APPROVED)


def test_rounding_boundary_half_up():
    # 1 x 0.005 -> taxable 0.01 (half up), gst 0.00.
    result = purchase_line(Decimal("1"), Decimal("0.005"), Decimal("18"), True, True, APPROVED)
    assert result.taxable_value == Decimal("0.01")
    assert result.line_total == Decimal("0.01")


def test_fractional_quantity_per_unit_cost_4_decimals():
    # 3 tins at 100 excl GST, 18% recoverable -> cost per tin 100.0000.
    result = purchase_line(Decimal("3"), Decimal("100"), Decimal("18"), True, True, APPROVED)
    assert result.inventory_cost_total == Decimal("300.00")
    assert result.inventory_cost_per_unit == Decimal("100.0000")
    assert result.inventory_cost_per_unit.as_tuple().exponent == -4


def test_fractional_quantity_non_recoverable_cost():
    # 2.5 tins at 200 excl GST, 18% non-recoverable -> cost 236.0000 per unit.
    result = purchase_line(Decimal("2.5"), Decimal("200"), Decimal("18"), False, True, APPROVED)
    assert result.taxable_value == Decimal("500.00")
    assert result.gst_amount == Decimal("90.00")
    assert result.non_recoverable_gst == Decimal("90.00")
    assert result.inventory_cost_total == Decimal("590.00")
    assert result.inventory_cost_per_unit == Decimal("236.0000")
    assert result.line_total == Decimal("590.00")


def test_fractional_quantity_q4_rounding_non_terminating_division():
    # 3 units; inventory_cost_total 100.01 / 3 = 33.33666... -> q4 rounds up to 33.3367.
    result = purchase_line(Decimal("3"), Decimal("33.3367"), Decimal("18"), True, True, APPROVED)
    assert result.taxable_value == Decimal("100.01")
    assert result.gst_amount == Decimal("18.00")
    assert result.inventory_cost_total == Decimal("100.01")
    assert result.inventory_cost_per_unit == Decimal("33.3367")
    assert result.inventory_cost_per_unit.as_tuple().exponent == -4
    assert result.line_total == Decimal("118.01")
