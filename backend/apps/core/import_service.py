"""Import commit service: commit a validated product import job in one transaction.

Implements blueprint s15.8 section "What the import does on confirm (one
transaction)" and s08 section 8.10.

Creates new companies and products, creates opening stock movements for rows
with opening_qty (average inventory cost starts at buying_price) through
StockService, updates master data for codes that already exist (never
overwriting with blanks unless clear_blank_fields is set), writes an import
record and audit entries via AuditService. Never overwrites stock quantity of
an existing product.
"""

from decimal import Decimal, InvalidOperation

from common.errors import (
    GST_RATE_NOT_APPROVED,
    PACK_CHANGE_NOT_ALLOWED,
    VALIDATION_ERROR,
)
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.catalog.models import Company, Product
from apps.catalog.services import has_stock_history
from apps.core.import_pipeline import PRODUCT_CODE_RE, _normalise_name
from apps.core.models import ImportJob
from apps.core.services import AuditService
from apps.stock.models import MovementType
from apps.stock.services import MovementRequest, StockService


class ImportCommitError(Exception):
    """Business-rule error carrying a standard error code and optional fields."""

    def __init__(self, code: str, message: str, fields: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.fields = fields or {}


class ImportService:
    """Write operations for committing validated import jobs."""

    @classmethod
    def commit_product_import(
        cls,
        *,
        job_id: int,
        rows: list[dict],
        clear_blank_fields: bool,
        request,
        actor,
    ) -> dict:
        """Commit a validated product import job atomically.

        Args:
            job_id: Id of the ImportJob (status must be VALIDATED).
            rows: Clean row dicts as returned by the validate endpoint.
            clear_blank_fields: Whether to overwrite existing fields with
                blanks when the import row omits them.
            request: HTTP request (for audit IP).
            actor: Authenticated user (for audit actor).

        Returns:
            Dict with job_id, status, committed_at, created_companies,
            created_products, updated_products, created_stock_movements.
        """
        with transaction.atomic():
            try:
                job = ImportJob.objects.select_for_update().get(pk=job_id)
            except ImportJob.DoesNotExist as exc:
                raise ImportCommitError(
                    VALIDATION_ERROR,
                    "Import job not found.",
                    {"job_id": "not found"},
                ) from exc

            if job.status != ImportJob.STATUS_VALIDATED:
                raise ImportCommitError(
                    VALIDATION_ERROR,
                    f"Import job is not in VALIDATED status (current: {job.status}).",
                    {"job_id": f"status is {job.status}"},
                )
            if job.entity != ImportJob.ENTITY_PRODUCTS:
                raise ImportCommitError(
                    VALIDATION_ERROR,
                    f"Import job entity is not 'products' (current: {job.entity}).",
                    {"job_id": f"entity is {job.entity}"},
                )

            if not rows:
                raise ImportCommitError(
                    VALIDATION_ERROR,
                    "At least one row is required to commit.",
                    {"rows": "empty"},
                )

            # --- Validate and normalise all rows before writing anything ---
            normalised: list[dict] = []
            for row in rows:
                normalised.append(cls._normalise_row(row))

            # --- Detect duplicate product codes (case-insensitive) within rows ---
            seen_codes: set[str] = set()
            for r in normalised:
                code = r["product_code"]
                if code in seen_codes:
                    raise ImportCommitError(
                        VALIDATION_ERROR,
                        f"Duplicate product code within the import: {code}.",
                        {"product_code": code, "code": "duplicate within import"},
                    )
                seen_codes.add(code)

            # --- Lock existing products so concurrent imports serialise ---
            codes = {r["product_code"] for r in normalised}
            existing_qs = (
                Product.objects.select_for_update().filter(product_code__in=codes).order_by("pk")
            )
            product_by_code = {p.product_code: p for p in existing_qs}

            # --- Resolve companies (lookup or create), dedup by normalised name ---
            company_by_key: dict[str, Company | None] = {}
            company_name_by_key: dict[str, str] = {}
            for r in normalised:
                norm_name = _normalise_name(r["company"])
                key = norm_name.lower()
                company_name_by_key.setdefault(key, norm_name)
                if key in company_by_key:
                    continue
                existing_company = Company.objects.filter(name__iexact=norm_name).first()
                company_by_key[key] = existing_company

            created_companies = 0
            created_company_audit: list[tuple[str, Company]] = []
            for key, company in list(company_by_key.items()):
                if company is None:
                    # Use the normalised spelling (first-seen spelling wins).
                    company = Company.objects.create(name=company_name_by_key[key], is_active=True)
                    company_by_key[key] = company
                    created_companies += 1
                    created_company_audit.append((key, company))

            # --- Create new products, collect opening-stock requests ---
            created_products = 0
            updated_products = 0
            product_created_audit: list[tuple[Product, dict]] = []
            product_updated_audit: list[tuple[Product, dict]] = []
            opening_requests: list[MovementRequest] = []
            movement_date = timezone.now().date()

            for r in normalised:
                code = r["product_code"]
                key = _normalise_name(r["company"]).lower()
                company = company_by_key[key]
                existing = product_by_code.get(code)

                if existing is not None:
                    before = cls._product_snapshot(existing)
                    cls._update_product_master_data(existing, r, company, clear_blank_fields)
                    updated_products += 1
                    product_updated_audit.append((existing, before))
                else:
                    product = cls._create_product(r, company)
                    created_products += 1
                    product_by_code[code] = product
                    product_created_audit.append((product, {}))

                    opening_qty = r.get("opening_qty")
                    if opening_qty is not None and opening_qty > 0:
                        buying_price = r["buying_price"]
                        if buying_price is None:
                            raise ImportCommitError(
                                VALIDATION_ERROR,
                                "buying_price is required when opening_qty is above 0.",
                                {"product_code": code, "buying_price": "required"},
                            )
                        opening_requests.append(
                            MovementRequest(
                                product_id=product.id,
                                movement_type=MovementType.OPENING,
                                quantity=opening_qty,
                                movement_date=movement_date,
                                unit_cost=buying_price,
                                reference_type="import",
                                reference_id=str(job.id),
                                reason="Opening stock from Excel import",
                            )
                        )

            # --- Opening stock movements go through StockService ---
            created_stock_movements = 0
            if opening_requests:
                movements = StockService.apply_movements(opening_requests)
                created_stock_movements = len(movements)

            # --- Audit entries for companies, products, and the import job ---
            for _key, company in created_company_audit:
                AuditService.record(
                    action="company.created",
                    entity_type="Company",
                    entity_id=str(company.id),
                    summary=f"Company '{company.name}' created via product import job {job.id}.",
                    before=None,
                    after={
                        "company_id": company.id,
                        "company_name": company.name,
                        "is_active": company.is_active,
                        "source": f"import job {job.id}",
                    },
                    request=request,
                    actor=actor,
                )

            for product, _before in product_created_audit:
                AuditService.record(
                    action="product.created",
                    entity_type="Product",
                    entity_id=str(product.id),
                    summary=(
                        f"Product '{product.product_code}' created via product import "
                        f"job {job.id}."
                    ),
                    before=None,
                    after=cls._product_snapshot(product),
                    request=request,
                    actor=actor,
                )

            for product, before in product_updated_audit:
                after = cls._product_snapshot(product)
                AuditService.record(
                    action="product.updated",
                    entity_type="Product",
                    entity_id=str(product.id),
                    summary=(
                        f"Product '{product.product_code}' updated via product import "
                        f"job {job.id}."
                    ),
                    before=before,
                    after=after,
                    request=request,
                    actor=actor,
                )

            # --- Update the import job ---
            job.status = ImportJob.STATUS_COMMITTED
            job.committed_at = timezone.now()
            job.save(update_fields=["status", "committed_at", "updated_at"])

            cls._audit_commit(
                job=job,
                created_companies=created_companies,
                created_products=created_products,
                updated_products=updated_products,
                created_stock_movements=created_stock_movements,
                request=request,
                actor=actor,
            )

        return {
            "job_id": job.id,
            "status": job.status,
            "committed_at": job.committed_at,
            "created_companies": created_companies,
            "created_products": created_products,
            "updated_products": updated_products,
            "created_stock_movements": created_stock_movements,
        }

    # ------------------------------------------------------------------
    # Row normalisation
    # ------------------------------------------------------------------

    @classmethod
    def _normalise_row(cls, row: dict) -> dict:
        """Clean and type-cast a single import row. Raises ImportCommitError on invalid data."""
        code = str(row.get("product_code") or "").strip().upper()
        if not code:
            raise ImportCommitError(
                VALIDATION_ERROR,
                "product_code is required.",
                {"product_code": "required"},
            )
        if not PRODUCT_CODE_RE.match(code):
            raise ImportCommitError(
                VALIDATION_ERROR,
                "Product code must contain 1-40 uppercase letters, digits, hyphens "
                "or slashes only (no spaces).",
                {"product_code": code},
            )

        company = str(row.get("company") or "").strip()
        if not company:
            raise ImportCommitError(
                VALIDATION_ERROR,
                "company is required.",
                {"company": "required"},
            )

        product_type = str(row.get("product_type") or "").strip()
        if not product_type:
            raise ImportCommitError(
                VALIDATION_ERROR,
                "product_type is required.",
                {"product_type": "required"},
            )

        pack_size = cls._decimal(row.get("pack_size"), "pack_size")
        if pack_size is None or pack_size <= 0:
            raise ImportCommitError(
                VALIDATION_ERROR,
                "pack_size must be greater than 0.",
                {"pack_size": "must be greater than 0"},
            )

        pack_unit = str(row.get("pack_unit") or "").strip()
        allowed_units = {"LTR", "ML", "KG", "G", "PCS", "SET", "MTR"}
        if pack_unit not in allowed_units:
            raise ImportCommitError(
                VALIDATION_ERROR,
                f"pack_unit must be one of: {', '.join(sorted(allowed_units))}.",
                {"pack_unit": "invalid pack unit"},
            )

        opening_qty = cls._decimal(row.get("opening_qty"), "opening_qty") or Decimal("0")
        if opening_qty < 0:
            raise ImportCommitError(
                VALIDATION_ERROR,
                "opening_qty must be non-negative.",
                {"opening_qty": "must be non-negative"},
            )

        buying_price = cls._decimal(row.get("buying_price"), "buying_price")
        if buying_price is not None and buying_price < 0:
            raise ImportCommitError(
                VALIDATION_ERROR,
                "buying_price must be non-negative.",
                {"buying_price": "must be non-negative"},
            )
        if opening_qty > 0 and buying_price is None:
            raise ImportCommitError(
                VALIDATION_ERROR,
                "buying_price is required when opening_qty is above 0.",
                {"buying_price": "required"},
            )

        selling_price = cls._decimal(row.get("selling_price"), "selling_price")
        if selling_price is not None and selling_price <= 0:
            raise ImportCommitError(
                VALIDATION_ERROR,
                "selling_price must be greater than 0.",
                {"selling_price": "must be greater than 0"},
            )

        gst_rate = cls._decimal(row.get("gst_rate"), "gst_rate")
        if gst_rate is not None and (gst_rate < 0 or gst_rate > 100):
            raise ImportCommitError(
                VALIDATION_ERROR,
                "gst_rate must be between 0 and 100.",
                {"gst_rate": "must be between 0 and 100"},
            )

        hsn_code = row.get("hsn_code")
        if hsn_code is not None:
            hsn_code = str(hsn_code).strip()
            if hsn_code == "":
                hsn_code = None

        min_stock = cls._decimal(row.get("min_stock"), "min_stock")
        if min_stock is not None and min_stock < 0:
            raise ImportCommitError(
                VALIDATION_ERROR,
                "min_stock must be non-negative.",
                {"min_stock": "must be non-negative"},
            )

        track_stock = str(row.get("track_stock") or "Y").strip().upper()
        if track_stock not in ("Y", "N"):
            raise ImportCommitError(
                VALIDATION_ERROR,
                "track_stock must be Y or N.",
                {"track_stock": "must be Y or N"},
            )
        active = str(row.get("active") or "Y").strip().upper()
        if active not in ("Y", "N"):
            raise ImportCommitError(
                VALIDATION_ERROR,
                "active must be Y or N.",
                {"active": "must be Y or N"},
            )

        return {
            "product_code": code,
            "company": company,
            "category": str(row.get("category") or "").strip() or None,
            "product_type": product_type,
            "sub_type": str(row.get("sub_type") or "").strip() or None,
            "sub_sub_type": str(row.get("sub_sub_type") or "").strip() or None,
            "pack_size": pack_size,
            "pack_unit": pack_unit,
            "opening_qty": opening_qty,
            "buying_price": buying_price,
            "selling_price": selling_price,
            "gst_rate": gst_rate,
            "hsn_code": hsn_code,
            "min_stock": min_stock,
            "track_stock": track_stock,
            "active": active,
            "description": str(row.get("description") or "").strip() or None,
        }

    @staticmethod
    def _decimal(value, field: str) -> Decimal | None:
        """Convert a value to Decimal, accepting strings/ints/Decimals. None if blank.

        Rejects booleans and non-finite Decimals (NaN / Infinity / -Infinity).
        """
        if value is None or value == "":
            return None
        if isinstance(value, bool):
            raise ImportCommitError(
                VALIDATION_ERROR,
                f"{field} must be a number, not a checkbox.",
                {field: "must be a number"},
            )
        try:
            result = Decimal(str(value))
        except (InvalidOperation, ValueError, TypeError) as exc:  # noqa: BLE001
            raise ImportCommitError(
                VALIDATION_ERROR,
                f"{field} must be a valid number.",
                {field: "must be a valid number"},
            ) from exc
        if not result.is_finite():
            raise ImportCommitError(
                VALIDATION_ERROR,
                f"{field} must be a finite number.",
                {field: "must be finite"},
            )
        return result

    # ------------------------------------------------------------------
    # Product create / update
    # ------------------------------------------------------------------

    @classmethod
    def _create_product(cls, r: dict, company: Company) -> Product:
        """Create a new product from a normalised row. Stock fields are NOT set."""
        gst_rate = r.get("gst_rate")
        if gst_rate is not None:
            from apps.core.validators import validate_gst_rate

            try:
                validate_gst_rate(gst_rate)
            except ValidationError as exc:
                raise ImportCommitError(
                    GST_RATE_NOT_APPROVED,
                    f"GST rate {gst_rate} is not an approved active rate.",
                    {"gst_rate": "not an approved active rate"},
                ) from exc

        product = Product(
            product_code=r["product_code"],
            company=company,
            category=r["category"],
            product_type=r["product_type"],
            sub_type=r["sub_type"],
            sub_sub_type=r["sub_sub_type"],
            description=r["description"],
            pack_size=r["pack_size"],
            pack_unit=r["pack_unit"],
            selling_price=r["selling_price"],
            gst_rate=r["gst_rate"],
            hsn_code=r["hsn_code"],
            min_stock=r["min_stock"],
            track_stock=r["track_stock"] == "Y",
            is_active=r["active"] == "Y",
        )
        cls._full_clean_product(product)
        product.save()
        return product

    @classmethod
    def _update_product_master_data(
        cls,
        product: Product,
        r: dict,
        company: Company,
        clear_blank_fields: bool,
    ) -> None:
        """Update master data fields on an existing product.

        Never overwrites with blanks unless clear_blank_fields is True.
        Never touches stock fields.
        """
        updates: dict = {}

        # Company: change only if the import names a different company.
        if company is not None and company.id != product.company_id:
            updates["company"] = company

        def _set(field: str, import_value, blank_value=None):
            if import_value is not None and import_value != "":
                updates[field] = import_value
            elif clear_blank_fields:
                updates[field] = blank_value

        _set("category", r["category"], None)
        _set("product_type", r["product_type"])
        _set("sub_type", r["sub_type"], None)
        _set("sub_sub_type", r["sub_sub_type"], None)
        _set("description", r["description"], None)

        if r["pack_size"] is not None:
            updates["pack_size"] = r["pack_size"]
        if r["pack_unit"]:
            updates["pack_unit"] = r["pack_unit"]

        # Pack change on a product with stock history is not allowed.
        if (
            ("pack_size" in updates and updates["pack_size"] != product.pack_size)
            or ("pack_unit" in updates and updates["pack_unit"] != product.pack_unit)
        ) and has_stock_history(product):
            raise ImportCommitError(
                PACK_CHANGE_NOT_ALLOWED,
                (
                    f"Pack size/unit cannot be changed for product "
                    f"{product.product_code} because it has stock history."
                ),
                {"product_code": product.product_code},
            )

        if r["selling_price"] is not None:
            updates["selling_price"] = r["selling_price"]
        elif clear_blank_fields:
            updates["selling_price"] = None

        gst_rate = r["gst_rate"]
        if gst_rate is not None:
            from apps.core.validators import validate_gst_rate

            try:
                validate_gst_rate(gst_rate)
            except ValidationError as exc:
                raise ImportCommitError(
                    GST_RATE_NOT_APPROVED,
                    f"GST rate {gst_rate} is not an approved active rate.",
                    {"gst_rate": "not an approved active rate"},
                ) from exc
            updates["gst_rate"] = gst_rate
        elif clear_blank_fields:
            updates["gst_rate"] = None

        if r["hsn_code"] is not None:
            updates["hsn_code"] = r["hsn_code"]
        elif clear_blank_fields:
            updates["hsn_code"] = None

        if r["min_stock"] is not None:
            updates["min_stock"] = r["min_stock"]
        elif clear_blank_fields:
            updates["min_stock"] = None

        if r["track_stock"] is not None:
            updates["track_stock"] = r["track_stock"] == "Y"
        elif clear_blank_fields:
            updates["track_stock"] = True

        if r["active"] is not None:
            updates["is_active"] = r["active"] == "Y"
        elif clear_blank_fields:
            updates["is_active"] = True

        if not updates:
            return

        # Set attributes on the instance before saving; save(update_fields=...)
        # persists instance attribute values, not the dict values.
        for field, value in updates.items():
            setattr(product, field, value)
        cls._full_clean_product(product)
        product.save(update_fields=sorted(updates.keys()))

    @classmethod
    def _full_clean_product(cls, product: Product) -> None:
        """Run Product.full_clean() and convert ValidationError to ImportCommitError."""
        try:
            product.full_clean()
        except ValidationError as exc:
            fields = {}
            if exc.message_dict:
                for field, messages in exc.message_dict.items():
                    fields[field] = "; ".join(str(m) for m in messages)
            raise ImportCommitError(
                VALIDATION_ERROR,
                "Product validation failed.",
                fields=fields or {"product": str(exc)},
            ) from exc

    @staticmethod
    def _product_snapshot(product: Product) -> dict:
        """Snapshot of product master-data fields for audit before/after."""
        return {
            "product_code": product.product_code,
            "company_id": product.company_id,
            "company_name": product.company.name,
            "category": product.category,
            "product_type": product.product_type,
            "sub_type": product.sub_type,
            "sub_sub_type": product.sub_sub_type,
            "description": product.description,
            "pack_size": str(product.pack_size) if product.pack_size is not None else None,
            "pack_unit": product.pack_unit,
            "selling_price": (
                str(product.selling_price) if product.selling_price is not None else None
            ),
            "gst_rate": str(product.gst_rate) if product.gst_rate is not None else None,
            "hsn_code": product.hsn_code,
            "min_stock": str(product.min_stock) if product.min_stock is not None else None,
            "track_stock": product.track_stock,
            "is_active": product.is_active,
        }

    # ------------------------------------------------------------------
    # Audit
    # ------------------------------------------------------------------

    @classmethod
    def _audit_commit(
        cls,
        *,
        job: ImportJob,
        created_companies: int,
        created_products: int,
        updated_products: int,
        created_stock_movements: int,
        request,
        actor,
    ) -> None:
        AuditService.record(
            action="import.committed",
            entity_type="ImportJob",
            entity_id=str(job.id),
            summary=(
                f"Import job {job.id} committed: "
                f"{created_companies} company(ies), {created_products} product(s) created, "
                f"{updated_products} product(s) updated, {created_stock_movements} "
                f"opening stock movement(s)."
            ),
            before=None,
            after={
                "job_id": job.id,
                "entity": job.entity,
                "filename": job.filename,
                "status": job.status,
                "committed_at": job.committed_at.isoformat() if job.committed_at else None,
                "created_companies": created_companies,
                "created_products": created_products,
                "updated_products": updated_products,
                "created_stock_movements": created_stock_movements,
            },
            request=request,
            actor=actor,
        )
