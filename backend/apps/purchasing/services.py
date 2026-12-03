"""Purchase service: create purchases atomically (T-402).

All stock mutations go through :class:`~apps.stock.services.StockService`.
Purchase totals and per-line GST figures come from the pure
:mod:`apps.purchasing.calc` module (T-401).
"""

import uuid
from decimal import Decimal

from common.errors import (
    GST_RATE_NOT_APPROVED,
    PAYMENT_EXCEEDS_DUE,
    PRODUCT_NOT_BILLING_READY,
    VALIDATION_ERROR,
)
from django.db import transaction
from django.db.models import F, Sum

from apps.catalog.models import Company, Product
from apps.core.models import AppSettings, GstRate
from apps.core.services import AuditService, next_number
from apps.purchasing.calc import PurchaseCalcError, purchase_line, purchase_totals
from apps.purchasing.models import CompanyPayment, Purchase, PurchaseItem
from apps.stock.exceptions import StockError
from apps.stock.models import MovementType
from apps.stock.services import MovementRequest, StockService

# Maximum value storable in a ``DECIMAL(12, 2)`` money column.
MAX_MONEY = Decimal("9999999999.99")


class PurchaseError(Exception):
    """Business-rule error carrying a standard error code and optional fields."""

    def __init__(self, code: str, message: str, fields: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.fields = fields or {}


class PurchaseService:
    """Write operations for purchases."""

    @classmethod
    def create_purchase(
        cls,
        *,
        company: Company,
        supplier_invoice_no: str,
        supplier_state: str,
        purchase_date,
        notes: str,
        items: list[dict],
        request,
        idempotency_key,
    ) -> Purchase:
        """Create a purchase atomically.

        ``items`` is a list of dicts with keys:
        ``product_id``, ``quantity`` (Decimal), ``unit_price`` (Decimal),
        ``gst_rate`` (Decimal, optional; defaults to the product's rate),
        ``itc_eligible`` (bool, optional; defaults to the settings default).

        Everything (validation, stock updates, audit, number generation) runs
        inside a single :func:`transaction.atomic` so a failure anywhere rolls
        back the whole document, including the purchase number series counter.
        """
        settings = AppSettings.get_settings()
        approved_rates = frozenset(
            GstRate.objects.filter(is_active=True).values_list("rate", flat=True)
        )

        shop_state = (settings.state_code or "").strip().upper()
        supplier_state = (supplier_state or "").strip().upper()
        same_state = bool(supplier_state and shop_state and supplier_state == shop_state)

        if not company.is_active:
            raise PurchaseError(
                VALIDATION_ERROR,
                "Company is not active.",
                {"company": str(company.id)},
            )
        if not items:
            raise PurchaseError(
                VALIDATION_ERROR,
                "At least one purchase item is required.",
                {"items": "empty"},
            )

        def _check_money(value: Decimal, field: str) -> None:
            if value > MAX_MONEY:
                raise PurchaseError(
                    VALIDATION_ERROR,
                    f"{field} value too large",
                    {field: "value too large"},
                )

        # --- Validate, calculate, and write everything inside one transaction ---
        with transaction.atomic():
            line_results: list[tuple] = []
            for item in items:
                product_id = item["product_id"]
                try:
                    product = Product.objects.get(pk=product_id)
                except Product.DoesNotExist:
                    raise PurchaseError(
                        VALIDATION_ERROR,
                        f"Unknown product id {product_id}",
                        {"product": str(product_id)},
                    ) from None
                if not product.is_active:
                    raise PurchaseError(
                        VALIDATION_ERROR,
                        f"Product {product.product_code} is not active.",
                        {"product": str(product_id)},
                    )

                # Billing-ready for GST only: an active approved GST rate and an
                # HSN code. Selling price is not required for a purchase.
                # ``gst_rate`` of ``Decimal("0.00")`` is valid (nil-rated) and
                # must not be rejected by a truthiness check.
                if (
                    product.gst_rate is None
                    or product.gst_rate not in approved_rates
                    or not product.hsn_code
                ):
                    raise PurchaseError(
                        PRODUCT_NOT_BILLING_READY,
                        (
                            f"Product {product.product_code} needs an active approved "
                            "GST rate and an HSN code before it can be purchased."
                        ),
                        {"product": str(product_id)},
                    )

                rate = item.get("gst_rate")
                if rate is None:
                    rate = product.gst_rate
                if rate not in approved_rates:
                    raise PurchaseError(
                        GST_RATE_NOT_APPROVED,
                        "GST rate is not an approved active rate.",
                        {"gst_rate": "not an approved rate"},
                    )

                itc_eligible = item.get("itc_eligible")
                if itc_eligible is None:
                    itc_eligible = settings.purchase_gst_recoverable_default

                try:
                    result = purchase_line(
                        item["quantity"],
                        item["unit_price"],
                        rate,
                        itc_eligible,
                        same_state,
                        approved_rates,
                    )
                except PurchaseCalcError as exc:
                    raise PurchaseError(exc.code, str(exc), dict(exc.fields)) from None

                _check_money(result.taxable_value, "taxable_value")
                _check_money(result.gst_amount, "gst_amount")
                _check_money(result.cgst, "cgst")
                _check_money(result.sgst, "sgst")
                _check_money(result.igst, "igst")
                _check_money(result.recoverable_gst, "recoverable_gst")
                _check_money(result.non_recoverable_gst, "non_recoverable_gst")
                _check_money(result.inventory_cost_total, "inventory_cost_total")
                _check_money(result.line_total, "line_total")

                line_results.append((product, item, result, rate, itc_eligible))

            totals = purchase_totals([result for _, _, result, _, _ in line_results])
            _check_money(totals.taxable_value, "taxable_total")
            _check_money(totals.gst_amount, "gst_total")
            _check_money(totals.cgst, "cgst_total")
            _check_money(totals.sgst, "sgst_total")
            _check_money(totals.igst, "igst_total")
            _check_money(totals.recoverable_gst, "recoverable_gst_total")
            _check_money(totals.non_recoverable_gst, "non_recoverable_gst_total")
            _check_money(totals.line_total, "grand_total")

            purchase_no = next_number("PUR", purchase_date)
            purchase = Purchase.objects.create(
                purchase_no=purchase_no,
                idempotency_key=idempotency_key,
                company=company,
                supplier_invoice_no=supplier_invoice_no or "",
                supplier_state=supplier_state,
                purchase_date=purchase_date,
                notes=notes or "",
                taxable_total=totals.taxable_value,
                cgst_total=totals.cgst,
                sgst_total=totals.sgst,
                igst_total=totals.igst,
                gst_total=totals.gst_amount,
                recoverable_gst_total=totals.recoverable_gst,
                non_recoverable_gst_total=totals.non_recoverable_gst,
                grand_total=totals.line_total,
                paid_amount=Decimal("0.00"),
                payment_status=Purchase.PaymentStatus.UNPAID,
            )

            movement_requests = [
                MovementRequest(
                    product_id=product.id,
                    movement_type=MovementType.PURCHASE,
                    quantity=item["quantity"],
                    movement_date=purchase_date,
                    unit_cost=result.inventory_cost_per_unit,
                    reference_type="purchase",
                    reference_id=str(purchase.id),
                    reason="",
                )
                for product, item, result, _, _ in line_results
            ]

            try:
                movements = StockService.apply_movements(movement_requests)
            except StockError as exc:
                raise PurchaseError(exc.code, str(exc), dict(exc.fields)) from None

            for (product, item, result, rate, itc_eligible), movement in zip(
                line_results, movements, strict=False
            ):
                PurchaseItem.objects.create(
                    purchase=purchase,
                    product=product,
                    quantity=item["quantity"],
                    unit_price=item["unit_price"],
                    taxable_value=result.taxable_value,
                    gst_rate=rate,
                    hsn_code=product.hsn_code,
                    cgst=result.cgst,
                    sgst=result.sgst,
                    igst=result.igst,
                    gst_amount=result.gst_amount,
                    itc_eligible=itc_eligible,
                    recoverable_gst=result.recoverable_gst,
                    non_recoverable_gst=result.non_recoverable_gst,
                    inventory_cost_total=result.inventory_cost_total,
                    inventory_cost_per_unit=result.inventory_cost_per_unit,
                    line_total=result.line_total,
                    avg_before=movement.avg_before,
                    avg_after=movement.avg_cost_after,
                )

            actor = getattr(request, "user", None)
            AuditService.record(
                action="purchase.created",
                entity_type="Purchase",
                entity_id=str(purchase.id),
                summary=(
                    f"Purchase {purchase.purchase_no} created for {company.name}: "
                    f"{purchase.grand_total}"
                ),
                before=None,
                after={
                    "purchase_no": purchase.purchase_no,
                    "company_id": company.id,
                    "company_name": company.name,
                    "supplier_invoice_no": purchase.supplier_invoice_no,
                    "supplier_state": purchase.supplier_state,
                    "purchase_date": str(purchase.purchase_date),
                    "grand_total": str(purchase.grand_total),
                    "taxable_total": str(purchase.taxable_total),
                    "gst_total": str(purchase.gst_total),
                    "recoverable_gst_total": str(purchase.recoverable_gst_total),
                    "non_recoverable_gst_total": str(purchase.non_recoverable_gst_total),
                    "payment_status": purchase.payment_status,
                },
                request=request,
                actor=actor,
            )

        return purchase


class CompanyPaymentError(Exception):
    """Business-rule error carrying a standard error code and optional fields."""

    def __init__(self, code: str, message: str, fields: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.fields = fields or {}


class CompanyPaymentService:
    """Write operations for company payments (T-403).

    Company dues are computed as purchases total minus payments made — there is
    no stored dues column on Company. A payment is split across the oldest
    unpaid purchases (by purchase_date, then id), updating each purchase's
    paid_amount and payment_status. A payment cannot exceed the company's
    outstanding dues (PAYMENT_EXCEEDS_DUE).
    """

    @classmethod
    def record_payment(
        cls,
        *,
        company: Company,
        amount: Decimal,
        payment_date,
        mode: str,
        reference: str,
        note: str,
        request,
        idempotency_key: uuid.UUID,
    ) -> list[CompanyPayment]:
        """Record a company payment atomically, split across oldest unpaid purchases.

        Returns the list of created CompanyPayment allocation rows. Each
        allocation row carries its own idempotency_key (second line of defence;
        the @idempotent decorator is the first).
        """
        # Validate amount before taking any lock.
        if not amount.is_finite():
            raise CompanyPaymentError(
                VALIDATION_ERROR,
                "Payment amount must be a finite number.",
                {"amount": "must be finite"},
            )
        if amount <= 0:
            raise CompanyPaymentError(
                VALIDATION_ERROR,
                "Payment amount must be greater than zero.",
                {"amount": "must be greater than zero"},
            )
        if amount > MAX_MONEY:
            raise CompanyPaymentError(
                VALIDATION_ERROR,
                "Payment amount too large.",
                {"amount": "value too large"},
            )
        # Validate idempotency key before taking any lock.
        try:
            key_uuid = uuid.UUID(str(idempotency_key))
        except (ValueError, TypeError, AttributeError) as err:
            raise CompanyPaymentError(
                VALIDATION_ERROR,
                "Idempotency-Key must be a valid UUID.",
                {"idempotency_key": "invalid UUID"},
            ) from err

        with transaction.atomic():
            # Lock the company row under the transaction so concurrent payments
            # for the same company serialise; dues are computed (not stored) so
            # this is the only lock needed to prevent double-allocation.
            company = Company.objects.select_for_update().get(pk=company.pk)
            if not company.is_active:
                raise CompanyPaymentError(
                    VALIDATION_ERROR,
                    "Company is not active.",
                    {"company": str(company.id)},
                )
            total_purchases = Purchase.objects.filter(company=company).aggregate(
                total=Sum("grand_total")
            )["total"] or Decimal("0")
            total_payments = CompanyPayment.objects.filter(company=company).aggregate(
                total=Sum("amount")
            )["total"] or Decimal("0")
            outstanding_dues = total_purchases - total_payments

            if amount > outstanding_dues:
                raise CompanyPaymentError(
                    PAYMENT_EXCEEDS_DUE,
                    (
                        f"Payment of {amount} exceeds outstanding dues of "
                        f"{outstanding_dues} for company {company.name}."
                    ),
                    {
                        "amount": "exceeds outstanding dues",
                        "outstanding_dues": str(outstanding_dues),
                    },
                )

            # Oldest unpaid purchases first; lock their rows too so the
            # paid_amount updates below cannot race with another writer.
            unpaid = (
                Purchase.objects.filter(company=company)
                .annotate(outstanding=F("grand_total") - F("paid_amount"))
                .filter(outstanding__gt=0)
                .order_by("purchase_date", "id")
                .select_for_update()
            )

            remaining = amount
            allocations: list[CompanyPayment] = []
            for purchase in unpaid:
                if remaining <= 0:
                    break
                purchase_outstanding = purchase.grand_total - purchase.paid_amount
                allocate = min(remaining, purchase_outstanding)

                cp = CompanyPayment.objects.create(
                    company=company,
                    purchase=purchase,
                    amount=allocate,
                    payment_date=payment_date,
                    mode=mode,
                    reference=reference or "",
                    note=note or "",
                    idempotency_key=uuid.uuid5(key_uuid, str(purchase.id)),
                )

                purchase.paid_amount = purchase.paid_amount + allocate
                if purchase.paid_amount >= purchase.grand_total:
                    purchase.payment_status = Purchase.PaymentStatus.PAID
                else:
                    purchase.payment_status = Purchase.PaymentStatus.PARTIAL
                purchase.save(update_fields=["paid_amount", "payment_status", "updated_at"])

                allocations.append(cp)
                remaining -= allocate

            actor = getattr(request, "user", None)
            AuditService.record(
                action="company_payment.created",
                entity_type="CompanyPayment",
                entity_id=str(allocations[0].id) if allocations else str(company.id),
                summary=(
                    f"Company payment of {amount} recorded for {company.name}: "
                    f"{len(allocations)} allocation(s), {remaining} unallocated"
                ),
                before=None,
                after={
                    "company_id": company.id,
                    "company_name": company.name,
                    "amount": str(amount),
                    "payment_date": str(payment_date),
                    "mode": mode,
                    "reference": reference,
                    "allocations": [
                        {
                            "purchase_id": a.purchase_id,
                            "purchase_no": a.purchase.purchase_no if a.purchase else None,
                            "amount": str(a.amount),
                        }
                        for a in allocations
                    ],
                    "outstanding_dues_before": str(outstanding_dues),
                    "outstanding_dues_after": str(outstanding_dues - amount),
                },
                request=request,
                actor=actor,
            )

        return allocations
