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
