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
from common.money import q2, q3
from django.db import transaction
from django.db.models import F, Sum

from apps.catalog.models import Company, Product
from apps.core.models import AppSettings, GstRate
from apps.core.services import AuditService, next_number
from apps.purchasing.calc import (
    PurchaseCalcError,
    PurchaseReturnLineResult,
    purchase_line,
    purchase_return_line,
    purchase_totals,
)
from apps.purchasing.models import (
    CompanyPayment,
    Purchase,
    PurchaseItem,
    PurchaseReturn,
    PurchaseReturnItem,
)
from apps.purchasing.selectors import get_company_ledger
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
            total_returns = PurchaseReturn.objects.filter(company=company).aggregate(
                total=Sum("total")
            )["total"] or Decimal("0")
            # Purchase returns reduce the company's computed dues (blueprint 6.9).
            outstanding_dues = total_purchases - total_payments - total_returns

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


class PurchaseReturnError(Exception):
    """Business-rule error carrying a standard error code and optional fields."""

    def __init__(self, code: str, message: str, fields: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.fields = fields or {}


class PurchaseReturnService:
    """Write operations for purchase returns (T-404).

    Returns stock to the company with GST reversed in proportion to the
    returned quantity, values the return at the inventory cost of the returned
    purchase line (provisional rule, open item 13.14), numbers from the ``PR``
    series and reduces the company's computed dues. All effects run inside one
    transaction and require an idempotency key.
    """

    @classmethod
    def create_purchase_return(
        cls,
        *,
        company: Company,
        return_date,
        reason: str,
        items: list[dict],
        request,
        idempotency_key,
    ) -> PurchaseReturn:
        """Create a purchase return atomically.

        ``items`` is a list of dicts with keys:
        ``product_id``, ``quantity`` (Decimal), ``purchase_item_id`` (int or
        None) and ``unit_price`` (Decimal, required when no purchase item is
        referenced).
        """
        settings = AppSettings.get_settings()
        approved_rates = frozenset(
            GstRate.objects.filter(is_active=True).values_list("rate", flat=True)
        )

        # Validate the idempotency key before taking any lock, matching
        # ``CompanyPaymentService.record_payment`` input hardening.
        try:
            uuid.UUID(str(idempotency_key))
        except (AttributeError, TypeError, ValueError) as exc:
            raise PurchaseReturnError(
                VALIDATION_ERROR,
                "Idempotency-Key must be a valid UUID.",
                {"idempotency_key": "invalid UUID"},
            ) from exc

        def _check_money(value: Decimal, field: str) -> None:
            if value > MAX_MONEY:
                raise PurchaseReturnError(
                    VALIDATION_ERROR,
                    f"{field} value too large",
                    {field: "value too large"},
                )

        def _provisional_return_valuation_cost(
            purchase_item: PurchaseItem, product: Product
        ) -> Decimal:
            """Provisional valuation cost (open item 13.14): the inventory cost
            of the returned purchase line; the running average is recalculated by
            ``apps.stock.costing.after_purchase_return`` through StockService for
            movement type ``PURCHASE_RETURN``."""
            return purchase_item.inventory_cost_per_unit

        # --- Everything that reads or mutates state runs inside one transaction ---
        with transaction.atomic():
            # Lock the company row under the transaction so concurrent returns for
            # the same company serialise; check is_active under the lock.
            company = Company.objects.select_for_update().get(pk=company.pk)
            if not company.is_active:
                raise PurchaseReturnError(
                    VALIDATION_ERROR,
                    "Company is not active.",
                    {"company": str(company.id)},
                )
            if not items:
                raise PurchaseReturnError(
                    VALIDATION_ERROR,
                    "At least one return item is required.",
                    {"items": "empty"},
                )

            # Lock Product rows ordered by pk so the inventory cost cannot become
            # stale before StockService.apply_movements().
            product_ids = sorted({item["product_id"] for item in items})
            products_by_id = {
                p.id: p
                for p in Product.objects.filter(pk__in=product_ids)
                .order_by("pk")
                .select_for_update()
            }

            # --- Validate every item and resolve figures under the lock ---
            resolved: list[dict] = []
            requested_by_pi: dict[int, Decimal] = {}
            for item in items:
                product_id = item["product_id"]
                product = products_by_id.get(product_id)
                if product is None:
                    raise PurchaseReturnError(
                        VALIDATION_ERROR,
                        f"Unknown product id {product_id}",
                        {"product": str(product_id)},
                    )
                if not product.is_active:
                    raise PurchaseReturnError(
                        VALIDATION_ERROR,
                        f"Product {product.product_code} is not active.",
                        {"product": str(product_id)},
                    )
                if (
                    product.gst_rate is None
                    or product.gst_rate not in approved_rates
                    or not product.hsn_code
                ):
                    raise PurchaseReturnError(
                        PRODUCT_NOT_BILLING_READY,
                        (
                            f"Product {product.product_code} needs an active approved "
                            "GST rate and an HSN code before it can be returned."
                        ),
                        {"product": str(product_id)},
                    )

                pi_id = item.get("purchase_item_id")
                purchase_item = None
                if pi_id is not None:
                    try:
                        purchase_item = PurchaseItem.objects.select_related("purchase").get(
                            pk=pi_id
                        )
                    except PurchaseItem.DoesNotExist:
                        raise PurchaseReturnError(
                            VALIDATION_ERROR,
                            f"Unknown purchase item id {pi_id}",
                            {"purchase_item": str(pi_id)},
                        ) from None
                    if purchase_item.product_id != product.id:
                        raise PurchaseReturnError(
                            VALIDATION_ERROR,
                            f"Purchase item {pi_id} does not belong to product {product.product_code}.",
                            {"purchase_item": str(pi_id)},
                        )
                    if purchase_item.purchase.company_id != company.id:
                        raise PurchaseReturnError(
                            VALIDATION_ERROR,
                            f"Purchase item {pi_id} does not belong to company {company.name}.",
                            {"purchase_item": str(pi_id)},
                        )
                    requested_by_pi[pi_id] = (
                        requested_by_pi.get(pi_id, Decimal("0")) + item["quantity"]
                    )

                if pi_id is not None:
                    # Provisional valuation (open item 13.14): value the return at
                    # the inventory cost of the returned purchase line; GST reversed
                    # in proportion to the returned quantity.
                    try:
                        result = purchase_return_line(
                            quantity=item["quantity"],
                            line_taxable_value=purchase_item.taxable_value,
                            line_gst_amount=purchase_item.gst_amount,
                            line_recoverable_gst=purchase_item.recoverable_gst,
                            line_non_recoverable_gst=purchase_item.non_recoverable_gst,
                            line_quantity=purchase_item.quantity,
                            valuation_cost_per_unit=_provisional_return_valuation_cost(
                                purchase_item, product
                            ),
                        )
                    except PurchaseCalcError as exc:
                        raise PurchaseReturnError(exc.code, str(exc), dict(exc.fields)) from None
                    rate = purchase_item.gst_rate
                    itc_eligible = purchase_item.itc_eligible
                    unit_price = purchase_item.unit_price
                    _check_money(result.taxable_value, "taxable_value")
                    _check_money(result.gst_amount, "gst_amount")
                    _check_money(result.recoverable_gst, "recoverable_gst")
                    _check_money(result.non_recoverable_gst, "non_recoverable_gst")
                    _check_money(result.line_total, "line_total")
                else:
                    # No purchase line referenced: value at the current average cost.
                    unit_price = item.get("unit_price")
                    if unit_price is None:
                        raise PurchaseReturnError(
                            VALIDATION_ERROR,
                            "unit_price is required when no purchase item is referenced.",
                            {"unit_price": "required"},
                        )
                    if product.avg_buying_price is None:
                        raise PurchaseReturnError(
                            VALIDATION_ERROR,
                            (
                                f"Product {product.product_code} has no inventory cost; "
                                "reference a purchase line or stock it first."
                            ),
                            {"product": str(product_id)},
                        )
                    rate = item.get("gst_rate")
                    if rate is None:
                        rate = product.gst_rate
                    if rate not in approved_rates:
                        raise PurchaseReturnError(
                            GST_RATE_NOT_APPROVED,
                            "GST rate is not an approved active rate.",
                            {"gst_rate": "not an approved rate"},
                        )
                    itc_eligible = item.get("itc_eligible")
                    if itc_eligible is None:
                        itc_eligible = settings.purchase_gst_recoverable_default
                    # No supplier state is known for an unreferenced return, so IGST
                    # applies (same_state=False). GST amount is identical regardless
                    # of the CGST/SGST split, which is not stored on return lines.
                    same_state = False
                    try:
                        line = purchase_line(
                            item["quantity"],
                            item["unit_price"],
                            rate,
                            itc_eligible,
                            same_state,
                            approved_rates,
                        )
                    except PurchaseCalcError as exc:
                        raise PurchaseReturnError(exc.code, str(exc), dict(exc.fields)) from None
                    result = PurchaseReturnLineResult(
                        taxable_value=line.taxable_value,
                        gst_amount=line.gst_amount,
                        recoverable_gst=line.recoverable_gst,
                        non_recoverable_gst=line.non_recoverable_gst,
                        line_total=line.line_total,
                        valuation_cost_per_unit=product.avg_buying_price,
                    )
                    unit_price = item["unit_price"]
                    _check_money(result.taxable_value, "taxable_value")
                    _check_money(result.gst_amount, "gst_amount")
                    _check_money(result.recoverable_gst, "recoverable_gst")
                    _check_money(result.non_recoverable_gst, "non_recoverable_gst")
                    _check_money(result.line_total, "line_total")

                resolved.append(
                    {
                        "product": product,
                        "purchase_item": purchase_item,
                        "result": result,
                        "rate": rate,
                        "itc_eligible": itc_eligible,
                        "unit_price": unit_price,
                        "quantity": item["quantity"],
                    }
                )

            # Lock referenced purchase items and enforce return <= purchased minus
            # already returned.
            if requested_by_pi:
                pi_ids = list(requested_by_pi.keys())
                purchase_items_qs = (
                    PurchaseItem.objects.filter(pk__in=pi_ids)
                    .select_related("purchase", "product")
                    .select_for_update()
                )
                pi_by_id = {pi.id: pi for pi in purchase_items_qs}
                for pi_id in pi_ids:
                    if pi_id not in pi_by_id:
                        raise PurchaseReturnError(
                            VALIDATION_ERROR,
                            f"Unknown purchase item id {pi_id}",
                            {"purchase_item": str(pi_id)},
                        )
                    already_returned = PurchaseReturnItem.objects.filter(
                        purchase_item_id=pi_id
                    ).aggregate(total=Sum("quantity"))["total"] or Decimal("0")
                    requested = requested_by_pi[pi_id]
                    remaining = pi_by_id[pi_id].quantity - already_returned
                    if requested > remaining:
                        raise PurchaseReturnError(
                            VALIDATION_ERROR,
                            (
                                f"Return of {requested} for purchase item {pi_id} exceeds "
                                f"remaining {remaining}."
                            ),
                            {"purchase_item": str(pi_id)},
                        )

            # Header totals + overflow guards before any row is created.
            total_taxable = Decimal("0.00")
            total_gst = Decimal("0.00")
            total_rec = Decimal("0.00")
            total_nonrec = Decimal("0.00")
            for entry in resolved:
                result = entry["result"]
                total_taxable += result.taxable_value
                total_gst += result.gst_amount
                total_rec += result.recoverable_gst
                total_nonrec += result.non_recoverable_gst

            _check_money(total_taxable, "taxable_total")
            _check_money(total_gst, "gst_total")
            _check_money(total_rec, "recoverable_total")
            _check_money(total_nonrec, "non_recoverable_total")
            header_total = total_taxable + total_gst
            _check_money(header_total, "total")

            return_no = next_number("PR", return_date)
            # ``purchase`` is the common purchase when all referenced items belong
            # to the same purchase; None when unreferenced or spanning purchases.
            purchases = {
                entry["purchase_item"].purchase
                for entry in resolved
                if entry["purchase_item"] is not None
            }
            purchase = purchases.pop() if len(purchases) == 1 else None
            purchase_return = PurchaseReturn.objects.create(
                return_no=return_no,
                idempotency_key=idempotency_key,
                company=company,
                purchase=purchase,
                return_date=return_date,
                reason=reason or "",
                taxable_total=q2(total_taxable),
                gst_total=q2(total_gst),
                recoverable_gst_reversed=q2(total_rec),
                non_recoverable_gst_reversed=q2(total_nonrec),
                total=q2(header_total),
            )

            movement_requests = []
            for entry in resolved:
                result = entry["result"]
                PurchaseReturnItem.objects.create(
                    purchase_return=purchase_return,
                    product=entry["product"],
                    purchase_item=entry["purchase_item"],
                    quantity=entry["quantity"],
                    unit_price=entry["unit_price"],
                    taxable_value=result.taxable_value,
                    gst_amount=result.gst_amount,
                    valuation_cost_per_unit=result.valuation_cost_per_unit,
                    line_total=result.line_total,
                )
                movement_requests.append(
                    MovementRequest(
                        product_id=entry["product"].id,
                        movement_type=MovementType.PURCHASE_RETURN,
                        quantity=entry["quantity"],
                        movement_date=return_date,
                        unit_cost=result.valuation_cost_per_unit,
                        reference_type="purchase_return",
                        reference_id=str(purchase_return.id),
                        reason=reason or "",
                    )
                )

            try:
                StockService.apply_movements(movement_requests)
            except StockError as exc:
                raise PurchaseReturnError(exc.code, str(exc), dict(exc.fields)) from None

            actor = getattr(request, "user", None)
            AuditService.record(
                action="purchase_return.created",
                entity_type="PurchaseReturn",
                entity_id=str(purchase_return.id),
                summary=(
                    f"Purchase return {purchase_return.return_no} created for "
                    f"{company.name}: {purchase_return.total}"
                ),
                before=None,
                after={
                    "return_no": purchase_return.return_no,
                    "company_id": company.id,
                    "company_name": company.name,
                    "purchase_id": purchase_return.purchase_id,
                    "return_date": str(purchase_return.return_date),
                    "reason": purchase_return.reason,
                    "taxable_total": str(purchase_return.taxable_total),
                    "gst_total": str(purchase_return.gst_total),
                    "recoverable_gst_reversed": str(purchase_return.recoverable_gst_reversed),
                    "non_recoverable_gst_reversed": str(
                        purchase_return.non_recoverable_gst_reversed
                    ),
                    "total": str(purchase_return.total),
                },
                request=request,
                actor=actor,
            )

        return purchase_return


class CompanyLedgerService:
    """Read-only company ledger (T-405).

    Company dues are computed as purchases total minus payments total minus
    purchase returns total; no dues column is stored on Company. Stock value is
    qty_on_hand x avg_buying_price across the company's products, where the
    stock fields are maintained exclusively by StockService. Company-wise sales
    and profit are not yet sourced from invoices (T-1102) and are reported as
    zero.

    The read query lives in :mod:`apps.purchasing.selectors`; this service only
    formats the raw aggregates as strings (money q2 / q3).
    """

    @classmethod
    def get_ledger(cls, company: Company) -> dict:
        """Return the ledger totals for ``company`` as strings (money q2)."""
        raw = get_company_ledger(company)
        return {
            "company": company.id,
            "company_name": company.name,
            "purchases_total": str(q2(raw["purchases_total"])),
            "payments_total": str(q2(raw["payments_total"])),
            "purchase_returns_total": str(q2(raw["purchase_returns_total"])),
            "outstanding_dues": str(q2(raw["outstanding_dues"])),
            "stock_units": str(q3(raw["stock_units"])),
            "stock_value": str(q2(raw["stock_value"])),
            "sales_total": str(q2(raw["sales_total"])),
            "gross_profit": str(q2(raw["gross_profit"])),
            "profit_after_commission": str(q2(raw["profit_after_commission"])),
            "net_profit": str(q2(raw["net_profit"])),
            "profit_complete": raw["profit_complete"],
        }
