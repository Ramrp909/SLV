"""Pure purchase-line GST calculation (T-401).

All functions are pure: no Django, no database, Decimal only. Rounding is
ROUND_HALF_UP to 2 decimals at line level for money totals (see common/money.py).

Blueprint 6.10 (Purchases): for each purchase line the system stores
taxable_value, cgst/sgst/igst, gst_amount, recoverable_gst,
non_recoverable_gst, inventory_cost_total (= taxable_value + non_recoverable),
inventory_cost_per_unit and line_total (including GST).

Recoverable GST is excluded from inventory cost; non-recoverable GST is
included. GST rates must be approved rates (passed in by the caller, never
hard-coded here).

Per-unit inventory cost is quantised to 4 decimals (q4), matching the stock
engine: Product.avg_buying_price and StockMovement.unit_cost are
decimal_places=4, StockService validates unit_cost to 4 decimals, and
costing.after_purchase returns q4 averages.
"""

from dataclasses import dataclass
from decimal import Decimal

from common.errors import GST_RATE_NOT_APPROVED, VALIDATION_ERROR
from common.money import D, q2, q4, safe_sum

ZERO_MONEY = Decimal("0.00")


class PurchaseCalcError(ValueError):
    """Raised when a purchase-line calculation input is invalid."""

    def __init__(self, code: str, message: str, fields: dict | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.fields = fields or {}


@dataclass(frozen=True)
class PurchaseLineResult:
    """Every stored figure for a single purchase line."""

    taxable_value: Decimal
    gst_amount: Decimal
    cgst: Decimal
    sgst: Decimal
    igst: Decimal
    recoverable_gst: Decimal
    non_recoverable_gst: Decimal
    inventory_cost_total: Decimal
    inventory_cost_per_unit: Decimal
    line_total: Decimal


def _require_finite(value: Decimal, field: str) -> Decimal:
    """Reject NaN and Infinity with a validation error."""
    if not value.is_finite():
        raise PurchaseCalcError(
            VALIDATION_ERROR,
            f"{field} must be a finite number",
            {field: "must be finite"},
        )
    return value


def purchase_line(
    quantity: Decimal,
    unit_price_excluding_gst: Decimal,
    gst_rate_percent: Decimal,
    itc_eligible: bool,
    same_state: bool,
    approved_rates: frozenset[Decimal],
) -> PurchaseLineResult:
    """Compute every GST and cost figure for a single purchase line.

    ``gst_rate_percent`` is a percent (e.g. ``Decimal("18")`` for 18%) and must
    be present in ``approved_rates``. ``same_state`` True selects CGST+SGST,
    False selects IGST.
    """
    quantity = _require_finite(D(quantity), "quantity")
    unit_price = _require_finite(D(unit_price_excluding_gst), "unit_price")
    rate = _require_finite(D(gst_rate_percent), "gst_rate")

    if quantity <= 0:
        raise PurchaseCalcError(
            VALIDATION_ERROR,
            "quantity must be positive",
            {"quantity": "must be positive"},
        )
    if unit_price < 0:
        raise PurchaseCalcError(
            VALIDATION_ERROR,
            "unit price must not be negative",
            {"unit_price": "must not be negative"},
        )
    if rate < 0:
        raise PurchaseCalcError(
            VALIDATION_ERROR,
            "gst rate must not be negative",
            {"gst_rate": "must not be negative"},
        )
    if rate not in approved_rates:
        raise PurchaseCalcError(
            GST_RATE_NOT_APPROVED,
            "gst rate is not an approved rate",
            {"gst_rate": "not an approved rate"},
        )

    taxable_value = q2(quantity * unit_price)
    gst_amount = q2(taxable_value * rate / Decimal("100"))

    if same_state:
        cgst = q2(gst_amount / Decimal("2"))
        sgst = gst_amount - cgst
        igst = ZERO_MONEY
    else:
        cgst = ZERO_MONEY
        sgst = ZERO_MONEY
        igst = gst_amount

    if itc_eligible:
        recoverable_gst = gst_amount
        non_recoverable_gst = ZERO_MONEY
    else:
        recoverable_gst = ZERO_MONEY
        non_recoverable_gst = gst_amount

    inventory_cost_total = q2(taxable_value + non_recoverable_gst)
    inventory_cost_per_unit = q4(inventory_cost_total / quantity)
    line_total = q2(taxable_value + gst_amount)

    return PurchaseLineResult(
        taxable_value=taxable_value,
        gst_amount=gst_amount,
        cgst=cgst,
        sgst=sgst,
        igst=igst,
        recoverable_gst=recoverable_gst,
        non_recoverable_gst=non_recoverable_gst,
        inventory_cost_total=inventory_cost_total,
        inventory_cost_per_unit=inventory_cost_per_unit,
        line_total=line_total,
    )


def purchase_totals(lines: list[PurchaseLineResult]) -> PurchaseLineResult:
    """Aggregate a list of line results into purchase header totals.

    ``inventory_cost_per_unit`` is not meaningful at header level and is
    returned as zero.
    """
    return PurchaseLineResult(
        taxable_value=q2(safe_sum(line.taxable_value for line in lines)),
        gst_amount=q2(safe_sum(line.gst_amount for line in lines)),
        cgst=q2(safe_sum(line.cgst for line in lines)),
        sgst=q2(safe_sum(line.sgst for line in lines)),
        igst=q2(safe_sum(line.igst for line in lines)),
        recoverable_gst=q2(safe_sum(line.recoverable_gst for line in lines)),
        non_recoverable_gst=q2(safe_sum(line.non_recoverable_gst for line in lines)),
        inventory_cost_total=q2(safe_sum(line.inventory_cost_total for line in lines)),
        inventory_cost_per_unit=ZERO_MONEY,
        line_total=q2(safe_sum(line.line_total for line in lines)),
    )


@dataclass(frozen=True)
class PurchaseReturnLineResult:
    """Every stored figure for a single purchase-return line.

    GST is reversed in proportion to the returned quantity (blueprint 6.9/6.10).
    The valuation cost per unit is the inventory cost of the purchase line being
    returned (provisional rule, open item 13.14); the running average is
    recalculated by ``apps.stock.costing.after_purchase_return`` through
    StockService for movement type ``PURCHASE_RETURN``.
    """

    taxable_value: Decimal
    gst_amount: Decimal
    recoverable_gst: Decimal
    non_recoverable_gst: Decimal
    line_total: Decimal
    valuation_cost_per_unit: Decimal


def purchase_return_line(
    *,
    quantity: Decimal,
    line_taxable_value: Decimal,
    line_gst_amount: Decimal,
    line_recoverable_gst: Decimal,
    line_non_recoverable_gst: Decimal,
    line_quantity: Decimal,
    valuation_cost_per_unit: Decimal,
) -> PurchaseReturnLineResult:
    """Reverse a purchase line's GST and value in proportion to ``quantity``.

    ``quantity`` must be positive and not exceed ``line_quantity`` (the
    originally purchased quantity). Each figure is quantised to 2 decimals with
    ROUND_HALF_UP; the valuation cost is passed through as-is (it is already a
    q4 inventory cost).
    """
    quantity = _require_finite(D(quantity), "quantity")
    line_taxable_value = _require_finite(D(line_taxable_value), "line_taxable_value")
    line_gst_amount = _require_finite(D(line_gst_amount), "line_gst_amount")
    line_recoverable_gst = _require_finite(D(line_recoverable_gst), "line_recoverable_gst")
    line_non_recoverable_gst = _require_finite(
        D(line_non_recoverable_gst), "line_non_recoverable_gst"
    )
    line_quantity = _require_finite(D(line_quantity), "line_quantity")
    valuation_cost_per_unit = _require_finite(D(valuation_cost_per_unit), "valuation_cost_per_unit")

    if quantity <= 0:
        raise PurchaseCalcError(
            VALIDATION_ERROR,
            "quantity must be positive",
            {"quantity": "must be positive"},
        )
    if line_quantity <= 0:
        raise PurchaseCalcError(
            VALIDATION_ERROR,
            "line quantity must be positive",
            {"line_quantity": "must be positive"},
        )
    if quantity > line_quantity:
        raise PurchaseCalcError(
            VALIDATION_ERROR,
            "return quantity cannot exceed the purchased quantity",
            {"quantity": "exceeds purchased quantity"},
        )
    if valuation_cost_per_unit < 0:
        raise PurchaseCalcError(
            VALIDATION_ERROR,
            "valuation cost must not be negative",
            {"valuation_cost_per_unit": "must not be negative"},
        )
    if line_taxable_value < 0:
        raise PurchaseCalcError(
            VALIDATION_ERROR,
            "line taxable value must not be negative",
            {"line_taxable_value": "must not be negative"},
        )
    if line_gst_amount < 0:
        raise PurchaseCalcError(
            VALIDATION_ERROR,
            "line GST amount must not be negative",
            {"line_gst_amount": "must not be negative"},
        )
    if line_recoverable_gst < 0:
        raise PurchaseCalcError(
            VALIDATION_ERROR,
            "line recoverable GST must not be negative",
            {"line_recoverable_gst": "must not be negative"},
        )
    if line_non_recoverable_gst < 0:
        raise PurchaseCalcError(
            VALIDATION_ERROR,
            "line non-recoverable GST must not be negative",
            {"line_non_recoverable_gst": "must not be negative"},
        )

    proportion = quantity / line_quantity
    taxable_value = q2(line_taxable_value * proportion)
    gst_amount = q2(line_gst_amount * proportion)
    recoverable_gst = q2(line_recoverable_gst * proportion)
    non_recoverable_gst = q2(line_non_recoverable_gst * proportion)
    line_total = q2(taxable_value + gst_amount)

    return PurchaseReturnLineResult(
        taxable_value=taxable_value,
        gst_amount=gst_amount,
        recoverable_gst=recoverable_gst,
        non_recoverable_gst=non_recoverable_gst,
        line_total=line_total,
        valuation_cost_per_unit=valuation_cost_per_unit,
    )
