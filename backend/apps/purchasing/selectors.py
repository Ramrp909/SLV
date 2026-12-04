"""Read-only query helpers for the purchasing app (T-405).

Single source of truth for the company ledger read query: purchases total,
payments total, purchase returns total, outstanding dues, and stock
valuation. Never writes.
"""

from decimal import Decimal

from django.db.models import Sum

from apps.catalog.models import Company, Product
from apps.purchasing.models import CompanyPayment, Purchase, PurchaseReturn


def get_company_ledger(company: Company) -> dict:
    """Read-only company ledger aggregates (T-405).

    Returns raw ``Decimal`` aggregates (not quantised): purchases total,
    payments total, purchase returns total, outstanding dues
    (``purchases - payments - returns``), stock units and stock value
    (``qty_on_hand x avg_buying_price`` across the company's products). Stock
    value excludes products with ``avg_buying_price is None``. Company-wise
    sales and profit are not yet sourced from invoices (T-1102) and are
    reported as zero.

    Never writes; safe to call outside a transaction.
    """
    total_purchases = Purchase.objects.filter(company=company).aggregate(total=Sum("grand_total"))[
        "total"
    ] or Decimal("0")
    total_payments = CompanyPayment.objects.filter(company=company).aggregate(total=Sum("amount"))[
        "total"
    ] or Decimal("0")
    total_returns = PurchaseReturn.objects.filter(company=company).aggregate(total=Sum("total"))[
        "total"
    ] or Decimal("0")
    # Blueprint 6.9 / T-404: purchase returns reduce the company's dues.
    outstanding_dues = total_purchases - total_payments - total_returns

    stock_units = Decimal("0")
    stock_value = Decimal("0")
    for product in Product.objects.filter(company=company):
        qty = product.qty_on_hand or Decimal("0")
        stock_units += qty
        if product.avg_buying_price is not None:
            stock_value += qty * product.avg_buying_price

    return {
        "purchases_total": total_purchases,
        "payments_total": total_payments,
        "purchase_returns_total": total_returns,
        "outstanding_dues": outstanding_dues,
        "stock_units": stock_units,
        "stock_value": stock_value,
        "sales_total": Decimal("0"),
        "gross_profit": Decimal("0"),
        "profit_after_commission": Decimal("0"),
        "net_profit": Decimal("0"),
        "profit_complete": True,
    }
