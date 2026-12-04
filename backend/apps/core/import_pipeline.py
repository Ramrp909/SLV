"""Import pipeline for Excel imports (T-501).

Pure parsing and validation logic for the product import framework.
Reads .xlsx files with openpyxl, validates the header row against the
template columns, and returns row-wise errors plus an error report.
Nothing is saved until a later stage commits the job.
"""

import re
from decimal import Decimal, InvalidOperation
from io import BytesIO
from pathlib import Path
from typing import Any

from openpyxl import Workbook, load_workbook
from openpyxl.utils import get_column_letter

from apps.catalog.models import Company, Product
from apps.core.models import GstRate, ImportJob

MAX_ROWS = 5000
ENTITY_PRODUCTS = "products"

# Columns from docs/templates/product-import-template.xlsx (Products sheet)
TEMPLATE_HEADERS: list[str] = [
    "product_code",
    "company",
    "category",
    "product_type",
    "sub_type",
    "sub_sub_type",
    "pack_size",
    "pack_unit",
    "opening_qty",
    "buying_price",
    "selling_price",
    "gst_rate",
    "hsn_code",
    "min_stock",
    "track_stock",
    "active",
    "description",
]

REQUIRED_COLUMNS: set[str] = {
    "product_code",
    "company",
    "product_type",
    "pack_size",
    "pack_unit",
}

ALLOWED_PACK_UNITS: set[str] = {"LTR", "ML", "KG", "G", "PCS", "SET", "MTR"}

# Product code pattern: 1-40 uppercase letters, digits, hyphen or slash only
# (applied after .strip().upper()). Matches catalog.models.PRODUCT_CODE_RE.
PRODUCT_CODE_RE = re.compile(r"^[A-Z0-9/\-]{1,40}$")

# Column index (0-based) lookups
COL_INDEX: dict[str, int] = {name: idx for idx, name in enumerate(TEMPLATE_HEADERS)}

# Internal key stashed on parsed rows to carry the real Excel row number.
_EXCEL_ROW_KEY = "_excel_row"


class ImportPipelineError(Exception):
    """Raised for unrecoverable import pipeline errors."""


def _is_formula(value: Any) -> bool:
    """Return True if the cell value looks like a formula."""
    return isinstance(value, str) and value.startswith("=")


def _is_blank(value: Any) -> bool:
    """Return True if the cell value is blank/empty."""
    return value is None or (isinstance(value, str) and value.strip() == "")


def _clean_text(value: Any) -> str | None:
    """Clean a text cell value."""
    if _is_blank(value):
        return None
    return str(value).strip()


def _clean_number(value: Any, field_name: str, excel_row: int) -> Decimal | None:
    """Clean and validate a numeric cell value.

    Rejects booleans, non-numeric strings, and non-finite decimals
    (NaN / Infinity / -Infinity) by raising ValueError.
    """
    if _is_blank(value):
        return None
    if isinstance(value, bool):
        raise ValueError(f"{field_name} must be a number, not a checkbox.")
    if isinstance(value, int | float):
        try:
            result = Decimal(str(value))
        except (InvalidOperation, ValueError) as err:
            raise ValueError(f"{field_name} must be a valid number.") from err
    elif isinstance(value, Decimal):
        result = value
    else:
        text = str(value).strip()
        try:
            result = Decimal(text)
        except (InvalidOperation, ValueError) as err:
            raise ValueError(f"{field_name} must be a valid number.") from err
    if not result.is_finite():
        raise ValueError(f"{field_name} must be a finite number.")
    return result


def parse_import_file(file_path: str | Path, entity: str) -> dict[str, Any]:
    """
    Parse an Excel import file.

    Opens the file through a binary stream (``with open(...)``) so no
    file descriptor stays locked on Windows, and loads with
    ``data_only=False`` so formula cells (``=...``) are seen and can be
    rejected rather than silently returning a cached value.

    Returns a dict with:
      - header_ok: bool
      - header_errors: list of str
      - rows: list of dicts (one per data row, keyed by header; each
        carries an internal ``_excel_row`` key with the real Excel row
        number)
      - row_count: int
    """
    if entity != ENTITY_PRODUCTS:
        raise ImportPipelineError(f"Unsupported import entity: {entity}")

    result: dict[str, Any] = {
        "header_ok": False,
        "header_errors": [],
        "rows": [],
        "row_count": 0,
    }

    try:
        with open(file_path, "rb") as fh:
            wb = load_workbook(fh, data_only=False)
    except Exception as exc:  # noqa: BLE001
        raise ImportPipelineError(f"Cannot open Excel file: {exc}") from exc

    try:
        # Find the Products sheet case-insensitively (template uses "Products")
        product_sheet = None
        for name in wb.sheetnames:
            if name.lower() == ENTITY_PRODUCTS.lower():
                product_sheet = name
                break
        if product_sheet is None:
            result["header_errors"] = [
                f"{ENTITY_PRODUCTS.title()} sheet not found in the workbook."
            ]
            return result

        ws = wb[product_sheet]

        # Reject merged cells anywhere in the sheet
        merged = []
        for merged_range in ws.merged_cells.ranges:
            merged.append(str(merged_range))
        if merged:
            result["header_errors"] = [f"Merged cells are not allowed: {', '.join(merged)}"]
            return result

        # Read header row (row 1). Guard against empty sheets safely.
        header_rows = list(ws.iter_rows(min_row=1, max_row=1, values_only=True))
        header_row = header_rows[0] if header_rows else []
        # Trim trailing empty header cells beyond the template width while
        # still flagging any unexpected non-blank column.
        headers = [str(h).strip() if h is not None else "" for h in header_row]
        while headers and headers[-1] == "":
            headers.pop()

        header_errors: list[str] = []
        if headers != TEMPLATE_HEADERS:
            missing = [h for h in TEMPLATE_HEADERS if h not in headers]
            extra = [h for h in headers if h not in TEMPLATE_HEADERS]
            if missing:
                header_errors.append(f"Missing columns: {', '.join(missing)}")
            if extra:
                header_errors.append(f"Unexpected columns: {', '.join(extra)}")
            if headers[: len(TEMPLATE_HEADERS)] != TEMPLATE_HEADERS:
                header_errors.append("Column order does not match the template.")

        if header_errors:
            result["header_errors"] = header_errors
            return result

        # Read data rows, rejecting formulas and enforcing row limit.
        # Blank rows are skipped BEFORE the MAX_ROWS check so a file with
        # exactly 5,000 data rows plus trailing blank formatted rows
        # succeeds, while more than 5,000 non-blank data rows fail.
        rows: list[dict[str, Any]] = []
        row_errors: list[str] = []
        for excel_row in range(2, ws.max_row + 1):
            raw = list(ws.iter_rows(min_row=excel_row, max_row=excel_row, values_only=True))[0]
            # Skip fully blank rows first.
            if all(_is_blank(v) for v in raw):
                continue
            if len(rows) >= MAX_ROWS:
                row_errors.append(f"File exceeds {MAX_ROWS} data rows.")
                break
            # Reject formulas in data cells.
            formula_cells = [
                get_column_letter(i + 1) + str(excel_row)
                for i, v in enumerate(raw)
                if _is_formula(v)
            ]
            if formula_cells:
                row_errors.append(
                    f"Row {excel_row}: formula not allowed in " f"{', '.join(formula_cells)}"
                )
                continue
            row_dict: dict[str, Any] = {}
            for col_name, idx in COL_INDEX.items():
                row_dict[col_name] = raw[idx] if idx < len(raw) else None
            row_dict[_EXCEL_ROW_KEY] = excel_row
            rows.append(row_dict)

        if row_errors:
            result["header_errors"] = row_errors
            return result

        result["header_ok"] = True
        result["rows"] = rows
        result["row_count"] = len(rows)
        return result
    finally:
        wb.close()


def validate_import_rows(
    rows: list[dict[str, Any]], entity: str
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """
    Validate parsed import rows per blueprint 15.8.

    Returns (valid_rows, errors) where:
      - valid_rows: list of dicts (cleaned, valid rows; internal row
        number metadata is stripped)
      - errors: list of dicts with "row" (real Excel row number) and
        "errors" mapping field name -> list of messages

    When a plain dict without ``_excel_row`` metadata is passed directly,
    the row number defaults to ``i + 2``.
    """
    valid_rows: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []

    seen_codes: set[str] = set()

    for i, row in enumerate(rows):
        excel_row = row.get(_EXCEL_ROW_KEY, i + 2)
        row_errors: dict[str, list[str]] = {}

        # Required fields
        for field in REQUIRED_COLUMNS:
            val = _clean_text(row.get(field))
            if not val:
                row_errors.setdefault(field, []).append("Required field is missing.")

        # product_code unique within file (case-insensitive)
        code = _clean_text(row.get("product_code"))
        if code:
            norm_code = code.upper()
            if norm_code in seen_codes:
                row_errors.setdefault("product_code", []).append(
                    "Duplicate product code within the file."
                )
            seen_codes.add(norm_code)

        # pack_size > 0
        pack_size_dec: Decimal | None = None
        try:
            pack_size_val = _clean_number(row.get("pack_size"), "pack_size", excel_row)
            if pack_size_val is not None:
                pack_size_dec = pack_size_val
                if pack_size_dec <= 0:
                    row_errors.setdefault("pack_size", []).append("Must be greater than 0.")
        except ValueError as exc:
            row_errors.setdefault("pack_size", []).append(str(exc))

        # pack_unit in allowed list
        pack_unit = _clean_text(row.get("pack_unit"))
        if pack_unit and pack_unit not in ALLOWED_PACK_UNITS:
            row_errors.setdefault("pack_unit", []).append(
                f"Must be one of: {', '.join(sorted(ALLOWED_PACK_UNITS))}."
            )

        # opening_qty >= 0 (separate try/except so an error here does not
        # hide an error in buying_price)
        opening_qty_dec: Decimal | None = None
        try:
            opening_qty_val = _clean_number(row.get("opening_qty"), "opening_qty", excel_row)
            if opening_qty_val is not None:
                opening_qty_dec = opening_qty_val
                if opening_qty_dec < 0:
                    row_errors.setdefault("opening_qty", []).append("Must be non-negative.")
        except ValueError as exc:
            row_errors.setdefault("opening_qty", []).append(str(exc))
            opening_qty_dec = None

        # buying_price >= 0 (when set)
        buying_price_dec: Decimal | None = None
        try:
            buying_price_val = _clean_number(row.get("buying_price"), "buying_price", excel_row)
            if buying_price_val is not None:
                buying_price_dec = buying_price_val
                if buying_price_dec < 0:
                    row_errors.setdefault("buying_price", []).append("Must be non-negative.")
        except ValueError as exc:
            row_errors.setdefault("buying_price", []).append(str(exc))
            buying_price_dec = None

        # buying_price required when opening_qty > 0
        if opening_qty_dec is not None and opening_qty_dec > 0:
            if buying_price_dec is None:
                row_errors.setdefault("buying_price", []).append(
                    "Required when opening quantity is above 0."
                )

        # selling_price > 0 (when set) — validated before row_errors branch
        selling_price_dec: Decimal | None = None
        try:
            selling_price_val = _clean_number(row.get("selling_price"), "selling_price", excel_row)
            if selling_price_val is not None:
                selling_price_dec = selling_price_val
                if selling_price_dec <= 0:
                    row_errors.setdefault("selling_price", []).append("Must be greater than 0.")
        except ValueError as exc:
            row_errors.setdefault("selling_price", []).append(str(exc))

        # gst_rate 0..100 (when set) — validated before row_errors branch
        gst_rate_dec: Decimal | None = None
        try:
            gst_rate_val = _clean_number(row.get("gst_rate"), "gst_rate", excel_row)
            if gst_rate_val is not None:
                gst_rate_dec = gst_rate_val
                if gst_rate_dec < 0 or gst_rate_dec > 100:
                    row_errors.setdefault("gst_rate", []).append("Must be between 0 and 100.")
        except ValueError as exc:
            row_errors.setdefault("gst_rate", []).append(str(exc))

        # min_stock >= 0 (when set) — validated before row_errors branch
        min_stock_dec: Decimal | None = None
        try:
            min_stock_val = _clean_number(row.get("min_stock"), "min_stock", excel_row)
            if min_stock_val is not None:
                min_stock_dec = min_stock_val
                if min_stock_dec < 0:
                    row_errors.setdefault("min_stock", []).append("Must be non-negative.")
        except ValueError as exc:
            row_errors.setdefault("min_stock", []).append(str(exc))

        # track_stock / active: Y or N
        for field in ("track_stock", "active"):
            val = _clean_text(row.get(field))
            if val is not None and val.upper() not in {"Y", "N"}:
                row_errors.setdefault(field, []).append("Must be Y or N.")

        if row_errors:
            errors.append({"row": excel_row, "errors": row_errors})
        else:
            clean_row: dict[str, Any] = {
                "product_code": code,
                "company": _clean_text(row.get("company")),
                "category": _clean_text(row.get("category")),
                "product_type": _clean_text(row.get("product_type")),
                "sub_type": _clean_text(row.get("sub_type")),
                "sub_sub_type": _clean_text(row.get("sub_sub_type")),
                "pack_size": str(pack_size_dec) if pack_size_dec is not None else None,
                "pack_unit": pack_unit,
                "opening_qty": str(opening_qty_dec) if opening_qty_dec is not None else None,
                "buying_price": str(buying_price_dec) if buying_price_dec is not None else None,
                "selling_price": str(selling_price_dec) if selling_price_dec is not None else None,
                "gst_rate": str(gst_rate_dec) if gst_rate_dec is not None else None,
                "hsn_code": _clean_text(row.get("hsn_code")),
                "min_stock": str(min_stock_dec) if min_stock_dec is not None else None,
                "track_stock": (
                    _clean_text(row.get("track_stock")).upper()
                    if not _is_blank(row.get("track_stock"))
                    else "Y"
                ),
                "active": (
                    _clean_text(row.get("active")).upper()
                    if not _is_blank(row.get("active"))
                    else "Y"
                ),
                "description": _clean_text(row.get("description")),
            }
            valid_rows.append(clean_row)

    return valid_rows, errors


def _normalise_name(value: str | None) -> str:
    """Trim and collapse repeated spaces in a name; empty/None -> ''."""
    if value is None:
        return ""
    return " ".join(str(value).split())


def _item_identity(product: Product) -> tuple:
    """Normalised item identity used to match an existing product."""
    return (
        _normalise_name(product.company.name).lower(),
        _normalise_name(product.product_type).lower(),
        product.pack_size,
        product.pack_unit,
    )


def _variant_identity(product: Product) -> tuple:
    """6-tuple item identity used for duplicate-variant (check 6) detection."""
    return (
        _normalise_name(product.company.name).lower(),
        _normalise_name(product.product_type).lower(),
        _normalise_name(product.sub_type).lower(),
        _normalise_name(product.sub_sub_type).lower(),
        product.pack_size,
        product.pack_unit,
    )


def _strip_internal(row: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of a row dict without internal pipeline keys."""
    return {k: v for k, v in row.items() if k != _EXCEL_ROW_KEY}


def validate_product_import_with_db(
    parsed_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    """
    DB-aware validation + preview for parsed product import rows.

    Implements blueprint s15.8 checks 2-10 on top of the T-501 parse
    (check 1 - headers/merged cells/formulas/MAX_ROWS - is handled by
    ``parse_import_file``). Nothing is written to the database here; the
    caller records only an ImportJob row.

    Returns a dict with:
      new_products, updated_products, new_companies, rows, errors,
      warnings, not_billing_ready_count, valid_rows, error_rows, status
    """
    valid_rows: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    new_companies: set[str] = set()
    not_billing_ready_count = 0

    seen_codes: set[str] = set()
    seen_file_identities: set[tuple] = set()
    seen_field_spellings: dict[str, dict[str, str]] = {
        "company": {},
        "product_type": {},
        "sub_type": {},
        "sub_sub_type": {},
    }

    # Load existing DB reference data once (read-only; nothing is written).
    existing_products = list(Product.objects.select_related("company").all())
    existing_company_names = {
        _normalise_name(c.name).lower(): c.name for c in Company.objects.all()
    }
    existing_db_identities = {_variant_identity(p) for p in existing_products}
    active_gst_rates = set(GstRate.objects.filter(is_active=True).values_list("rate", flat=True))

    for row in parsed_rows or []:
        excel_row = row.get(_EXCEL_ROW_KEY)
        row_errors: dict[str, list[str]] = {}

        def clean_num(field: str, row: dict, excel_row: int, row_errors: dict) -> Decimal | None:
            try:
                return _clean_number(row.get(field), field, excel_row)
            except ValueError as exc:
                row_errors.setdefault(field, []).append(str(exc))
                return None

        # ---- field-level cleaning (checks 2 and 4) ----
        code = _clean_text(row.get("product_code"))
        company = _clean_text(row.get("company"))
        category = _clean_text(row.get("category"))
        product_type = _clean_text(row.get("product_type"))
        sub_type = _clean_text(row.get("sub_type"))
        sub_sub_type = _clean_text(row.get("sub_sub_type"))
        pack_size_dec = clean_num("pack_size", row, excel_row, row_errors)
        pack_unit = _clean_text(row.get("pack_unit"))
        opening_qty_dec = clean_num("opening_qty", row, excel_row, row_errors)
        buying_price_dec = clean_num("buying_price", row, excel_row, row_errors)
        selling_price_dec = clean_num("selling_price", row, excel_row, row_errors)
        gst_rate_dec = clean_num("gst_rate", row, excel_row, row_errors)
        hsn_code = _clean_text(row.get("hsn_code"))
        min_stock_dec = clean_num("min_stock", row, excel_row, row_errors)
        track_stock = _clean_text(row.get("track_stock"))
        active = _clean_text(row.get("active"))
        description = _clean_text(row.get("description"))

        # Required fields
        for field in REQUIRED_COLUMNS:
            if not _clean_text(row.get(field)):
                row_errors.setdefault(field, []).append("Required field is missing.")

        # product_code format + within-file uniqueness (check 5)
        norm_code: str | None = None
        if code:
            norm_code = code.strip().upper()
            if not PRODUCT_CODE_RE.match(norm_code):
                row_errors.setdefault("product_code", []).append(
                    "Product code must contain 1-40 uppercase letters, digits, "
                    "hyphens or slashes only (no spaces)."
                )
            if norm_code in seen_codes:
                row_errors.setdefault("product_code", []).append(
                    "Duplicate product code within the file."
                )
            seen_codes.add(norm_code)

        if pack_size_dec is not None and pack_size_dec <= 0:
            row_errors.setdefault("pack_size", []).append("Must be greater than 0.")
        if pack_unit and pack_unit not in ALLOWED_PACK_UNITS:
            row_errors.setdefault("pack_unit", []).append(
                f"Must be one of: {', '.join(sorted(ALLOWED_PACK_UNITS))}."
            )
        if opening_qty_dec is not None and opening_qty_dec < 0:
            row_errors.setdefault("opening_qty", []).append("Must be non-negative.")
        if buying_price_dec is not None and buying_price_dec < 0:
            row_errors.setdefault("buying_price", []).append("Must be non-negative.")
        if opening_qty_dec is not None and opening_qty_dec > 0 and buying_price_dec is None:
            row_errors.setdefault("buying_price", []).append(
                "Required when opening quantity is above 0."
            )
        if selling_price_dec is not None and selling_price_dec <= 0:
            row_errors.setdefault("selling_price", []).append("Must be greater than 0.")
        if gst_rate_dec is not None and (gst_rate_dec < 0 or gst_rate_dec > 100):
            row_errors.setdefault("gst_rate", []).append("Must be between 0 and 100.")
        if min_stock_dec is not None and min_stock_dec < 0:
            row_errors.setdefault("min_stock", []).append("Must be non-negative.")
        for field, val in (("track_stock", track_stock), ("active", active)):
            if val is not None and val.upper() not in {"Y", "N"}:
                row_errors.setdefault(field, []).append("Must be Y or N.")

        if row_errors:
            errors.append({"row": excel_row, "errors": row_errors})
            continue

        # ---- clean row built only when there are no field errors ----
        clean_row: dict[str, Any] = {
            "product_code": norm_code,
            "company": company,
            "category": category,
            "product_type": product_type,
            "sub_type": sub_type,
            "sub_sub_type": sub_sub_type,
            "pack_size": str(pack_size_dec) if pack_size_dec is not None else None,
            "pack_unit": pack_unit,
            "opening_qty": str(opening_qty_dec) if opening_qty_dec is not None else None,
            "buying_price": (str(buying_price_dec) if buying_price_dec is not None else None),
            "selling_price": (str(selling_price_dec) if selling_price_dec is not None else None),
            "gst_rate": str(gst_rate_dec) if gst_rate_dec is not None else None,
            "hsn_code": hsn_code,
            "min_stock": str(min_stock_dec) if min_stock_dec is not None else None,
            "track_stock": track_stock.upper() if track_stock else "Y",
            "active": active.upper() if active else "Y",
            "description": description,
            "_excel_row": excel_row,
        }

        # ---- check 3: GST rate must be an approved active rate (blank passes) ----
        if gst_rate_dec is not None:
            if gst_rate_dec not in active_gst_rates:
                row_errors.setdefault("gst_rate", []).append(
                    f"GST rate {gst_rate_dec} is not an approved active rate. "
                    "Add this rate in Settings > GST rates first."
                )
                errors.append({"row": excel_row, "errors": row_errors})
                continue

        # ---- check 9: not billing ready count ----
        if selling_price_dec is None or gst_rate_dec is None or _is_blank(hsn_code):
            not_billing_ready_count += 1

        # ---- normalised values for identity / spelling checks ----
        norm_company = _normalise_name(company)
        norm_company_lower = norm_company.lower()
        norm_pt = _normalise_name(product_type)
        norm_pt_lower = norm_pt.lower()
        norm_st = _normalise_name(sub_type)
        norm_st_lower = norm_st.lower()
        norm_sst = _normalise_name(sub_sub_type)
        norm_sst_lower = norm_sst.lower()

        # ---- check 8: company spelling variant + new company ----
        company_is_new = norm_company_lower not in existing_company_names
        if company_is_new:
            new_companies.add(company)
        else:
            existing_name = existing_company_names.get(norm_company_lower)
            if existing_name and existing_name != company:
                warnings.append(
                    {
                        "row": excel_row,
                        "field": "company",
                        "message": (
                            f"Company '{company}' differs only by case/spacing "
                            f"from existing '{existing_name}'."
                        ),
                    }
                )

        # spelling-variant tracking for company vs earlier rows
        prev_company = seen_field_spellings["company"].get(norm_company_lower)
        if prev_company is not None and prev_company != company:
            warnings.append(
                {
                    "row": excel_row,
                    "field": "company",
                    "message": (
                        f"Company '{company}' differs only by case/spacing from "
                        f"earlier row '{prev_company}'."
                    ),
                }
            )
        seen_field_spellings["company"].setdefault(norm_company_lower, company)

        # ---- check 5: product_code vs DB (new / updated / different-item) ----
        existing_product = None
        if norm_code:
            qs = Product.objects.select_related("company").filter(product_code__iexact=norm_code)
            existing_product = qs.first()

        # identity per check 5: (company, product_type, pack_size, pack_unit)
        # Compare pack_size as Decimal so 20 matches 20.000.
        identity_5 = (norm_company_lower, norm_pt_lower, pack_size_dec, pack_unit or "")

        if existing_product:
            ep = existing_product
            ep_identity_5 = (
                _normalise_name(ep.company.name).lower(),
                _normalise_name(ep.product_type).lower(),
                ep.pack_size,
                ep.pack_unit,
            )
            if identity_5 == ep_identity_5:
                # updated_products (master data update preview)
                pass
            else:
                row_errors.setdefault("product_code", []).append(
                    "Product code already used by a different item."
                )
                errors.append({"row": excel_row, "errors": row_errors})
                continue
        else:
            # new product: check 6 duplicate-variant within file and vs DB
            identity_6 = (
                norm_company_lower,
                norm_pt_lower,
                norm_st_lower,
                norm_sst_lower,
                pack_size_dec,
                pack_unit or "",
            )
            if identity_6 in seen_file_identities:
                warnings.append(
                    {
                        "row": excel_row,
                        "field": "product_code",
                        "message": (
                            f"Duplicate item variant under a different product code "
                            f"'{norm_code}'."
                        ),
                    }
                )
            if identity_6 in existing_db_identities:
                warnings.append(
                    {
                        "row": excel_row,
                        "field": "product_code",
                        "message": (
                            f"Item variant matches an existing product under a "
                            f"different code '{norm_code}'."
                        ),
                    }
                )
            seen_file_identities.add(identity_6)

        # ---- check 7: selling below buying ----
        if selling_price_dec is not None and buying_price_dec is not None:
            if selling_price_dec < buying_price_dec:
                warnings.append(
                    {
                        "row": excel_row,
                        "field": "selling_price",
                        "message": (
                            f"Selling price {selling_price_dec} is below buying "
                            f"price {buying_price_dec}."
                        ),
                    }
                )
        elif (
            selling_price_dec is not None
            and buying_price_dec is None
            and existing_product is not None
            and existing_product.avg_buying_price is not None
            and selling_price_dec < existing_product.avg_buying_price
        ):
            warnings.append(
                {
                    "row": excel_row,
                    "field": "selling_price",
                    "message": (
                        f"Selling price {selling_price_dec} is below existing "
                        f"average buying price {existing_product.avg_buying_price}."
                    ),
                }
            )

        # ---- check 8: spelling variants for product_type/sub_type/sub_sub_type ----
        for field_name, value, norm_val_lower in (
            ("product_type", product_type, norm_pt_lower),
            ("sub_type", sub_type, norm_st_lower),
            ("sub_sub_type", sub_sub_type, norm_sst_lower),
        ):
            if not value:
                continue
            # vs earlier rows in the file (case-insensitive)
            prev = seen_field_spellings[field_name].get(norm_val_lower)
            if prev is not None and prev != value:
                warnings.append(
                    {
                        "row": excel_row,
                        "field": field_name,
                        "message": (
                            f"{field_name} '{value}' differs only by case/spacing "
                            f"from earlier row '{prev}'."
                        ),
                    }
                )
            seen_field_spellings[field_name].setdefault(norm_val_lower, value)
            # vs existing DB products (case-insensitive)
            for p in existing_products:
                db_val = getattr(p, field_name)
                if (
                    db_val
                    and _normalise_name(db_val).lower() == norm_val_lower
                    and str(db_val) != value
                ):
                    warnings.append(
                        {
                            "row": excel_row,
                            "field": field_name,
                            "message": (
                                f"{field_name} '{value}' differs only by case/spacing "
                                f"from existing '{db_val}'."
                            ),
                        }
                    )
                    break

        # ---- classify as new or updated ----
        if existing_product:
            clean_row["_preview_kind"] = "updated"
        else:
            clean_row["_preview_kind"] = "new"

        valid_rows.append(clean_row)

    # ---- split valid rows into new_products / updated_products / rows ----
    new_products: list[dict[str, Any]] = []
    updated_products: list[dict[str, Any]] = []
    rows: list[dict[str, Any]] = []
    for r in valid_rows:
        kind = r.pop("_preview_kind", "new")
        stripped = _strip_internal(r)
        rows.append(stripped)
        if kind == "updated":
            updated_products.append(stripped)
        else:
            new_products.append(stripped)

    error_rows = len(errors)
    status_value = ImportJob.STATUS_FAILED if error_rows else ImportJob.STATUS_VALIDATED

    return {
        "new_products": new_products,
        "updated_products": updated_products,
        "new_companies": sorted(new_companies),
        "rows": rows,
        "errors": errors,
        "warnings": warnings,
        "not_billing_ready_count": not_billing_ready_count,
        "valid_rows": len(valid_rows),
        "error_rows": error_rows,
        "status": status_value,
    }


def build_error_report(
    entity: str,
    filename: str,
    errors: list[dict[str, Any]],
    total_rows: int,
    valid_rows: int,
) -> dict[str, Any]:
    """
    Build a structured error report for download/preview.

    Returns a dict suitable for JSON serialization.
    """
    error_rows = len(errors)
    return {
        "entity": entity,
        "filename": filename,
        "status": ImportJob.STATUS_FAILED if errors else ImportJob.STATUS_VALIDATED,
        "total_rows": total_rows,
        "valid_rows": valid_rows,
        "error_rows": error_rows,
        "rows": errors,
    }


def build_error_report_xlsx(
    report: dict[str, Any],
) -> bytes:
    """
    Build a downloadable Excel error report from a build_error_report()
    dict and return it as bytes.

    Columns: Row, Field, Error.
    """
    wb = Workbook()
    ws = wb.active
    ws.title = "Import Errors"
    ws.append(["Row", "Field", "Error"])
    for row_entry in report.get("rows", []):
        row_no = row_entry.get("row", "")
        for field, messages in row_entry.get("errors", {}).items():
            for message in messages:
                ws.append([row_no, field, message])
    buffer = BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def create_import_job(
    entity: str,
    filename: str,
    total_rows: int = 0,
    valid_rows: int = 0,
    error_rows: int = 0,
    errors_json: list[dict[str, Any]] | None = None,
    status: str = ImportJob.STATUS_FAILED,
) -> ImportJob:
    """
    Create an ImportJob record.

    Returns the created ImportJob instance.
    """
    return ImportJob.objects.create(
        entity=entity,
        filename=filename,
        status=status,
        total_rows=total_rows,
        valid_rows=valid_rows,
        error_rows=error_rows,
        errors_json=errors_json,
    )
