# Task Report: T-502 Validate/preview endpoint (Excel Import)

- Status: review
- Agent Manager session ID: —
- Task card: docs/ai-build-task-planner.md (Phase 5, T-502)
- Depends on: T-501 (approved)

## 1. Verified project path and branch
- `git branch --show-current` → `phase-5-excelimport`
- Phase-4 tasks T-401 through T-405 marked `approved` in `docs/workflow/phase-4-purchasing-status.md`

## 2. Exact files created
- `backend/apps/core/test_import_validate_api.py` — API tests (`pytest.mark.api`, 30 tests) covering all 10 blueprint s15.8 checks plus auth/405/nothing-saved proofs
- `docs/workflow/reports/T-502-report.md` — this report

## 3. Exact files modified
- `backend/apps/core/import_pipeline.py` — added `PRODUCT_CODE_RE`, `_normalise_name`, `_item_identity`, `_strip_internal` and `validate_product_import_with_db(parsed_rows)` implementing blueprint s15.8 checks 2-10 (DB-aware validator). Check 1 (headers/merged cells/formulas/MAX_ROWS) remains in `parse_import_file` (T-501).
- `backend/apps/core/views.py` — replaced commit/placeholder/template views with a thin `ImportProductValidateView` (POST only, `http_method_names=["post"]` → clean 405 `METHOD_NOT_ALLOWED` for non-POST). Uses `validate_product_import_with_db`; records only an `ImportJob` row. Removed `FileResponse`/`settings`/`NOT_FOUND` string literal usage.
- `backend/apps/core/serializers.py` — `ImportValidateResponseSerializer` now returns `job_id, status, total_rows, valid_rows, error_rows, not_billing_ready_count, new_products, updated_products, new_companies, rows, errors, warnings`. Removed `ImportCommitRequestSerializer`/`ImportCommitResponseSerializer`.
- `backend/apps/core/urls.py` — kept only `import/products/validate/`; removed `commit/` and `template/` routes (T-503/T-504).
- `docs/openapi.json` — regenerated via `manage.py spectacular --validate --fail-on-warn --format openapi-json --file ../docs/openapi.json` (4-space indent; only `/api/v1/import/products/validate/` present).
- `docs/workflow/phase-5-import-status.md` — T-502 status → `review`, report path set.

## 4. Summary of implementation
`POST /api/v1/import/products/validate/`:
- Auth: `IsAuthenticated`. Standard `{code, message, fields}` error format. Trailing slashes.
- Uploads `.xlsx` to a temp file, runs `parse_import_file` (T-501 check 1), then `validate_product_import_with_db` (checks 2-10).
- Creates exactly one `ImportJob` (status `VALIDATED` if no errors else `FAILED`); nothing is written to `Company`/`Product`/`StockMovement`/product or company `AuditLog`.
- Preview response: `job_id`, `status`, `total_rows`, `valid_rows`, `error_rows`, `not_billing_ready_count`, `new_products`, `updated_products`, `new_companies`, `rows`, `errors`, `warnings`.
- Non-POST returns clean 405 `METHOD_NOT_ALLOWED` (via `http_method_names=["post"]` + standard exception handler).
- Idempotency-Key not required for validate (read-ish), per AGENTS.md rule 9 note.

Blueprint s15.8 checks implemented in `validate_product_import_with_db`:
1. Headers/merged cells/formulas/MAX_ROWS — `parse_import_file` (T-501).
2. Required columns, `Decimal` numerics (finite), positive `pack_size`, `pack_unit` in `{LTR, ML, KG, G, PCS, SET, MTR}`.
3. `gst_rate` (when provided) must be in the prefetched `active_gst_rates` set; unapproved/inactive → `GST_RATE_NOT_APPROVED` error referencing Settings > GST rates; blank passes (counted not billing-ready).
4. `buying_price` required when `opening_qty > 0`.
5. `product_code` matches `PRODUCT_CODE_RE` (`^[A-Z0-9/\-]{1,40}$` after `.strip().upper()`), unique case-insensitively within file; vs DB: no existing → `new_products`; same normalised item identity → `updated_products`; different item → error "Product code already used by a different item".
6. Warning: duplicate normalised `(company, product_type, sub_type, sub_sub_type, pack_size, pack_unit)` under a different `product_code` (earlier row or DB).
7. Warning: `selling_price < buying_price` (or `< avg_buying_price` of existing product when buying omitted).
8. Warning: spelling variant (case/collapsed-spaces) for `company`/`product_type`/`sub_type`/`sub_sub_type` vs earlier row or DB.
9. `not_billing_ready_count`: rows missing `selling_price`, `gst_rate`, or `hsn_code`.
10. Preview response shape (above); nothing saved except `ImportJob`; clean 405 for non-POST.

Money/quantities use `decimal.Decimal` only; preview serializes them as strings (never float), per AGENTS.md rules 2 & 12.

## 5. Business rules implemented
- Blueprint s08 section 8.10: `/import/products/validate/` endpoint.
- Blueprint 15.8: all 10 Excel import format checks.
- AGENTS.md rule 6: stock fields read/written only through `StockService` — import pipeline never writes stock.
- AGENTS.md rule 14: deactivate, never delete (not applicable here; no deletions).

## 6. Tests added
- `test_import_validate_api.py` (api, 30 tests): auth 401, missing file 400, GET 405, valid file → VALIDATED job + preview, wrong headers → FAILED, missing required field, pack_size <= 0, invalid pack_unit, approved/unapproved/blank gst_rate, buying_price required when opening_qty>0, invalid product_code format, duplicate within file, product code used by different DB item, new product → `new_products`, same-identity existing product → `updated_products`, duplicate-variant warning, selling-below-buying warning, company spelling-variant warning, not_billing_ready_count, response shape, nothing-saved proof (Company/Product/StockMovement counts unchanged, only ImportJob added).
- Every check (1-10) has both a passing test and a failing/warning-triggered test.
- `VALID_ROW` gst_rate approved via `approve_gst_rate("18.00")` in `setUp`.

## 7. Exact commands executed and results (from `backend/`)
- `ruff check .` → All checks passed
- `ruff format --check .` → All files formatted
- `python manage.py makemigrations --check --dry-run` → No changes detected
- `python manage.py spectacular --validate --fail-on-warn --format openapi-json --file ../docs/openapi.json` → success (regenerated docs/openapi.json)
- `python manage.py spectacular --validate --fail-on-warn --file NUL` → success
- `pytest apps/core -q -k "import and validate"` → 48 passed
- `pytest apps/core -q` → 230 passed
- `pytest common/tests/test_errors_db.py acceptance/test_gate_docs_acceptance.py -q` → 3 passed
- `git --no-pager diff --stat` → only T-502 scoped files changed (see section 8)

## 8. git diff --stat
- M backend/apps/core/import_pipeline.py
- M backend/apps/core/serializers.py
- M backend/apps/core/urls.py
- M backend/apps/core/views.py
- M docs/openapi.json
- ?? backend/apps/core/test_import_validate_api.py
- M docs/workflow/phase-5-import-status.md
- ?? docs/workflow/reports/T-502-report.md

## 9. Tests not executed and reasons
- None: all required selections pass.

## 10. Blueprint or architecture conflicts
- None. Commit (`import/products/commit/`) deferred to T-503; template download (`import/products/template/`) deferred to T-504 — both intentionally excluded from T-502 per review findings.

## 11. Decisions requiring project-owner input
- None.

## 12. Remaining issues
- None.

## 13. Done-when requirements
- Done when all 10 blueprint s15.8 checks are implemented and tested, the validate endpoint returns the specified preview shape, nothing is saved except an ImportJob, and all verification commands pass. → SATISFIED.

The implementation is ready for independent review. Do NOT approve or commit; await project-owner review.
