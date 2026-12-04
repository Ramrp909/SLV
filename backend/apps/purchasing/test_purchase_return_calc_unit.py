"""Unit tests for apps/purchasing/calc.py purchase-return line calculation.

Pure logic, no database. GST rates (5, 12, 18) and all amounts are illustrative
test data only and must never be treated as verified shop rates.

Covers blueprint 6.9/6.10: GST reversed in proportion to the returned quantity,
and the provisional valuation (open item 13.14) at the returned purchase line's
inventory cost with the average recalculated by
``apps.stock.costing.after_purchase_return`` through StockService.
"""

from decimal import Decimal

import pytest
from common.errors import VALIDATION_ERROR

from apps.purchasing.calc import (
    PurchaseCalcError,
    PurchaseReturnLineResult,
    purchase_return_line,
)

pytestmark = pytest.mark.unit

RATE_18 = Decimal("18")
APPROVED = frozenset({Decimal("5"), RATE_18})


def _return_line(
    quantity,
    line_taxable_value,
    line_gst_amount,
    line_recoverable_gst,
    line_non_recoverable_gst,
    line_quantity,
    valuation_cost_per_unit,
):
    return purchase_return_line(
        quantity=Decimal(str(quantity)),
        line_taxable_value=Decimal(str(line_taxable_value)),
        line_gst_amount=Decimal(str(line_gst_amount)),
        line_recoverable_gst=Decimal(str(line_recoverable_gst)),
        line_non_recoverable_gst=Decimal(str(line_non_recoverable_gst)),
        line_quantity=Decimal(str(line_quantity)),
        valuation_cost_per_unit=Decimal(str(valuation_cost_per_unit)),
    )


def test_recoverable_gst_reversed_in_proportion():
    # Purchased 10 tins: taxable 4000, GST 720 (all recoverable), cost 400/unit.
    # Return 5 tins -> exactly half reversed.
    result = _return_line(
        5,
        Decimal("4000.00"),
        Decimal("720.00"),
        Decimal("720.00"),
        Decimal("0.00"),
        Decimal("10"),
        Decimal("400.0000"),
    )
    assert result == PurchaseReturnLineResult(
        taxable_value=Decimal("2000.00"),
        gst_amount=Decimal("360.00"),
        recoverable_gst=Decimal("360.00"),
        non_recoverable_gst=Decimal("0.00"),
        line_total=Decimal("2360.00"),
        valuation_cost_per_unit=Decimal("400.0000"),
    )


def test_non_recoverable_gst_reversed_in_proportion():
    # Purchased 10 tins: taxable 3000, GST 540 (all non-recoverable).
    # Return 4 tins -> 40% reversed.
    result = _return_line(
        4,
        Decimal("3000.00"),
        Decimal("540.00"),
        Decimal("0.00"),
        Decimal("540.00"),
        Decimal("10"),
        Decimal("354.0000"),
    )
    assert result.taxable_value == Decimal("1200.00")
    assert result.gst_amount == Decimal("216.00")
    assert result.recoverable_gst == Decimal("0.00")
    assert result.non_recoverable_gst == Decimal("216.00")
    assert result.line_total == Decimal("1416.00")
    assert result.valuation_cost_per_unit == Decimal("354.0000")


def test_full_quantity_return_reverses_entire_line():
    # Returning the full purchased quantity reverses the whole line.
    result = _return_line(
        Decimal("10"),
        Decimal("4000.00"),
        Decimal("720.00"),
        Decimal("720.00"),
        Decimal("0.00"),
        Decimal("10"),
        Decimal("400.0000"),
    )
    assert result.taxable_value == Decimal("4000.00")
    assert result.gst_amount == Decimal("720.00")
    assert result.recoverable_gst == Decimal("720.00")
    assert result.line_total == Decimal("4720.00")


def test_partial_quantity_rounds_each_figure_half_up():
    # 3 of 10 tins: taxable 4000*0.3 = 1200, gst 720*0.3 = 216 exactly.
    result = _return_line(
        Decimal("3"),
        Decimal("4000.00"),
        Decimal("720.00"),
        Decimal("720.00"),
        Decimal("0.00"),
        Decimal("10"),
        Decimal("400.0000"),
    )
    assert result.taxable_value == Decimal("1200.00")
    assert result.gst_amount == Decimal("216.00")
    assert result.recoverable_gst == Decimal("216.00")
    assert result.line_total == Decimal("1416.00")


def test_return_quantity_exceeds_purchased_rejected():
    with pytest.raises(PurchaseCalcError) as cm:
        _return_line(
            Decimal("11"),
            Decimal("4000.00"),
            Decimal("720.00"),
            Decimal("720.00"),
            Decimal("0.00"),
            Decimal("10"),
            Decimal("400.0000"),
        )
    assert cm.value.code == VALIDATION_ERROR
    assert "quantity" in cm.value.fields


def test_zero_return_quantity_rejected():
    with pytest.raises(PurchaseCalcError) as cm:
        _return_line(
            Decimal("0"),
            Decimal("4000.00"),
            Decimal("720.00"),
            Decimal("720.00"),
            Decimal("0.00"),
            Decimal("10"),
            Decimal("400.0000"),
        )
    assert cm.value.code == VALIDATION_ERROR


def test_negative_return_quantity_rejected():
    with pytest.raises(PurchaseCalcError) as cm:
        _return_line(
            Decimal("-2"),
            Decimal("4000.00"),
            Decimal("720.00"),
            Decimal("720.00"),
            Decimal("0.00"),
            Decimal("10"),
            Decimal("400.0000"),
        )
    assert cm.value.code == VALIDATION_ERROR


def test_zero_line_quantity_rejected():
    with pytest.raises(PurchaseCalcError) as cm:
        _return_line(
            Decimal("5"),
            Decimal("4000.00"),
            Decimal("720.00"),
            Decimal("720.00"),
            Decimal("0.00"),
            Decimal("0"),
            Decimal("400.0000"),
        )
    assert cm.value.code == VALIDATION_ERROR


def test_negative_valuation_cost_rejected():
    with pytest.raises(PurchaseCalcError) as cm:
        _return_line(
            Decimal("5"),
            Decimal("4000.00"),
            Decimal("720.00"),
            Decimal("720.00"),
            Decimal("0.00"),
            Decimal("10"),
            Decimal("-100.0000"),
        )
    assert cm.value.code == VALIDATION_ERROR


def test_nan_input_rejected():
    nan = Decimal("NaN")
    with pytest.raises(PurchaseCalcError) as cm:
        purchase_return_line(
            quantity=nan,
            line_taxable_value=Decimal("4000.00"),
            line_gst_amount=Decimal("720.00"),
            line_recoverable_gst=Decimal("720.00"),
            line_non_recoverable_gst=Decimal("0.00"),
            line_quantity=Decimal("10"),
            valuation_cost_per_unit=Decimal("400.0000"),
        )
    assert cm.value.code == VALIDATION_ERROR
