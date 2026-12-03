"""Models for the purchasing app: Purchase and PurchaseItem (blueprint 7.3).

Append-only records: issued purchases are never edited or deleted; corrections
are purchase returns or new rows.
"""

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import CheckConstraint, F, Index, Q

from apps.catalog.models import Company, Product


class Purchase(models.Model):
    """One purchase entry (stock in) from a company / supplier.

    Header totals are the sum of the line figures calculated by
    ``apps.purchasing.calc`` (T-401) and stored separately per line.
    """

    class PaymentStatus(models.TextChoices):
        UNPAID = "UNPAID", "Unpaid"
        PARTIAL = "PARTIAL", "Partially paid"
        PAID = "PAID", "Paid"

    purchase_no = models.CharField(max_length=20, unique=True)
    idempotency_key = models.UUIDField(unique=True)
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="purchases")
    supplier_invoice_no = models.CharField(max_length=100, blank=True, default="")
    supplier_state = models.CharField(max_length=100, blank=True, default="")
    purchase_date = models.DateField()
    taxable_total = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    cgst_total = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    sgst_total = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    igst_total = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    gst_total = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    recoverable_gst_total = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    non_recoverable_gst_total = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    grand_total = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    paid_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    payment_status = models.CharField(
        max_length=10, choices=PaymentStatus.choices, default=PaymentStatus.UNPAID
    )
    notes = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-purchase_date", "-id"]
        indexes = [
            Index(fields=["company", "purchase_date"], name="purchase_company_date_idx"),
            Index(fields=["payment_status"], name="purchase_payment_status_idx"),
        ]
        constraints = [
            CheckConstraint(check=Q(grand_total__gte=0), name="purchase_grand_total_nonnegative"),
            CheckConstraint(check=Q(paid_amount__gte=0), name="purchase_paid_amount_nonnegative"),
            CheckConstraint(
                check=Q(paid_amount__lte=F("grand_total")),
                name="purchase_paid_amount_lte_grand_total",
            ),
        ]

    def __str__(self):
        return self.purchase_no


class PurchaseItem(models.Model):
    """One line of a purchase: product, quantity, unit price excl. GST, GST split.

    ``inventory_cost_per_unit`` = (taxable_value + non_recoverable_gst) / quantity,
    quantised to 4 decimals for the stock engine. ``avg_before`` / ``avg_after``
    snapshot the product's weighted-average inventory cost around this line's
    stock movement.
    """

    purchase = models.ForeignKey(Purchase, on_delete=models.PROTECT, related_name="items")
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="purchase_items")
    quantity = models.DecimalField(max_digits=10, decimal_places=3)
    unit_price = models.DecimalField(max_digits=12, decimal_places=2)
    taxable_value = models.DecimalField(max_digits=12, decimal_places=2)
    gst_rate = models.DecimalField(max_digits=5, decimal_places=2)
    hsn_code = models.CharField(max_length=8)
    cgst = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    sgst = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    igst = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    gst_amount = models.DecimalField(max_digits=12, decimal_places=2)
    itc_eligible = models.BooleanField(default=True)
    recoverable_gst = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    non_recoverable_gst = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    inventory_cost_total = models.DecimalField(max_digits=12, decimal_places=2)
    inventory_cost_per_unit = models.DecimalField(max_digits=14, decimal_places=4)
    line_total = models.DecimalField(max_digits=12, decimal_places=2)
    avg_before = models.DecimalField(max_digits=14, decimal_places=4, null=True, blank=True)
    avg_after = models.DecimalField(max_digits=14, decimal_places=4, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]
        indexes = [
            Index(fields=["purchase", "id"], name="purchase_item_purchase_id_idx"),
            Index(fields=["product"], name="purchase_item_product_idx"),
        ]
        constraints = [
            CheckConstraint(check=Q(quantity__gt=0), name="purchase_item_quantity_positive"),
            CheckConstraint(
                check=Q(unit_price__gte=0), name="purchase_item_unit_price_nonnegative"
            ),
        ]

    def __str__(self):
        return f"{self.purchase.purchase_no} x {self.product.product_code}"


class CompanyPayment(models.Model):
    """One payment to a company, optionally allocated to a specific purchase.

    Append-only: company payments are never edited or deleted; corrections are
    new rows. ``purchase`` is nullable so a payment can exist without being
    allocated to a purchase (future: unallocated company credit). When a payment
    is split across purchases, one row is created per purchase allocation.
    ``company dues`` is computed as ``sum(purchase.grand_total) - sum(amount)``
    across this company's payments; no dues column is stored on Company.
    """

    class PaymentMode(models.TextChoices):
        CASH = "CASH", "Cash"
        UPI = "UPI", "UPI"
        CARD = "CARD", "Card"
        BANK = "BANK", "Bank transfer"
        CHEQUE = "CHEQUE", "Cheque"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="company_payments")
    purchase = models.ForeignKey(
        Purchase,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="company_payments",
    )
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    payment_date = models.DateField()
    mode = models.CharField(max_length=10, choices=PaymentMode.choices)
    reference = models.CharField(max_length=100, blank=True, default="")
    note = models.TextField(blank=True, default="")
    idempotency_key = models.UUIDField(unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-payment_date", "-id"]
        indexes = [
            Index(fields=["company", "payment_date"], name="cpay_comp_date_idx"),
            Index(fields=["purchase"], name="cpay_purchase_idx"),
        ]
        constraints = [
            CheckConstraint(check=Q(amount__gt=0), name="company_payment_amount_positive"),
        ]

    def __str__(self):
        return f"{self.company.name} payment {self.amount} on {self.payment_date}"

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise ValidationError(
                "Company payment is append-only; existing entries cannot be modified."
            )
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Company payment is append-only; entries cannot be deleted.")
