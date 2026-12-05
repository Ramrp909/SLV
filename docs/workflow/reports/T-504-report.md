# T-504 Report — Template Download + Product Excel Export

## Summary

Implemented T-504 (Phase 5, Excel Import) per blueprint s08 section 8.10 and
s15 (product master Excel import format and rules).

## Endpoints

- `GET /api/v1/import/products/template/` — serves the real template workbook
  (`docs/templates/product-import-template.xlsx`) as an attachment.
- `GET /api/v1/products/export/?format=xlsx` — exports products to Excel,
  honouring the same list filters as `/api/v1/products/`.

Both endpoints:
- Require `IsAuthenticated` (401 without a token).
- Return `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`
  with `Content-Disposition: attachment; filename="..."`.
- Reject `POST`/`PUT`/`PATCH`/`DELETE` with 405 `METHOD_NOT_ALLOWED`.
- Use `decimal.Decimal` for money/quantities, never float.

## Template (`GET /api/v1/import/products/template/`)

- Serves the real file from `settings.BASE_DIR.parent / "docs" / "templates" /
  product-import-template.xlsx`; returns a clean 404 (`NOT_FOUND`, standard
  error format) if the file is missing.
- The downloaded workbook contains all 4 sheets (`Instructions`, `Products`,
  `Example`, `Lists`); the `Products` sheet header row matches
  `TEMPLATE_HEADERS` exactly and parses cleanly through `parse_import_file`.

## Export (`GET /api/v1/products/export/?format=xlsx`)

- Default (`?format` omitted) and `?format=xlsx` both return `.xlsx`.
- `?format=csv` / any non-`xlsx` value returns 400 `VALIDATION_ERROR` in the
  standard error format.
- Reuses `_build_product_queryset(request)`, so every product list filter
  (`company`, `category`, `product_type`, `sub_type`, `sub_sub_type`,
  `pack_unit`, `is_active`, `track_stock`, `billing_ready`, `stock_status`,
  `search`, `ordering`) works identically on export, propagating filter 400
  error responses cleanly.
- Writes all products with current master data. Stock columns
  (`opening_qty` -> `qty_on_hand`, `buying_price` -> `avg_buying_price`) read
  the StockService-managed quantities and are never written through
  `Product.save()`.
- Built with the reusable `ExcelExporter` (`common/excel.py`) using
  `TEMPLATE_HEADERS` on a `"Products"` sheet. `ExcelExporter` writes
  `decimal.Decimal` values directly (no float conversion) and exposes
  `to_bytes()` / `to_file_response(filename)`.

## Round-trip

Exported bytes parse cleanly with `parse_import_file`, validate cleanly
(`status == VALIDATED`, `error_rows == 0`), and commit leaves existing stock
untouched (existing products are treated as updates; opening stock applies only
to new products).

## Files changed

- `backend/common/excel.py` (new) — `ExcelExporter` + `SheetSpec`.
- `backend/common/tests/test_excel_exporter_unit.py` (new) — 5 unit tests,
  `pytest.mark.unit`.
- `backend/apps/core/views.py` — `ImportProductTemplateView` serves the real
  template file + 405 handlers; removed `ImportProductExportView`.
- `backend/apps/core/urls.py` — removed `import/products/export/` route.
- `backend/apps/core/test_import_template_export_api.py` (rewritten) —
  template API tests, `pytest.mark.api`.
- `backend/apps/catalog/views.py` — new `ProductExportView`.
- `backend/apps/catalog/urls.py` — mounted `products/export/`.
- `backend/apps/catalog/test_product_export_api.py` (new) — export API tests
  incl. round-trip re-import, `pytest.mark.api`.
- `docs/openapi.json` — regenerated.
- `docs/workflow/reports/T-504-report.md` (new) — this report.
- `docs/workflow/phase-5-import-status.md` — T-503 → approved, T-504 → review.

## Verification (from `backend/`)

- `ruff check .` — passed
- `ruff format --check .` — passed
- `manage.py makemigrations --check --dry-run` — no changes
- `manage.py spectacular --validate --fail-on-warn --format openapi-json --file ../docs/openapi.json` — passed (zero warnings; both new GET routes appear in schema)
- `pytest common/tests/test_openapi_db.py -q` — passed (route coverage + slash/auth conventions)
- `pytest -m unit -q` — passed
- `pytest -q -k export` — passed
- `pytest apps/core apps/catalog -q` — passed
- `pytest common/tests/test_errors_db.py apps/stock/test_stock_rules_db.py acceptance/test_gate_docs_acceptance.py -q` — passed
