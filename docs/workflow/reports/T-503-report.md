# T-503 Report — Commit Import Endpoint (products)

## Summary

Implemented `POST /api/v1/import/products/commit/` — the commit endpoint for
validated product Excel imports (blueprint s15.8 section "What the import does
on confirm (one transaction)" and s08 section 8.10).

## What the commit does (one transaction)

- Creates new companies and products
- Creates opening stock movements for rows with `opening_qty` (average
  inventory cost starts at `buying_price`) — through `StockService` with
  `select_for_update` row lock (AGENTS.md rule 6)
- Updates master data (names, prices, GST, HSN, min stock) for codes that
  already exist — never overwriting with blanks unless the owner ticks
  `clear_blank_fields`
- Never overwrites stock quantity of an existing product
- Writes audit entries via `AuditService` for `company.created`,
  `product.created`, `product.updated`, and `import.committed`
- Sets `ImportJob` status `VALIDATED -> COMMITTED` (or `FAILED` on error),
  `committed_at` set

## Endpoint

- `POST /api/v1/import/products/commit/` (trailing slash)
- Auth: `IsAuthenticated`
- Requires `Idempotency-Key` header (unique constraint, idempotent replay)
- Standard error format: `{ "code", "message", "fields" }`
- Money/quantities use `decimal.Decimal`, never float; `ROUND_HALF_UP` via
  `q2`/`q3` helpers
- Runs inside `transaction.atomic()`
- Stock changes only through `StockService` (AGENTS.md rule 6)

## Files changed

- `backend/apps/core/import_service.py` (new) — `ImportService.commit_product_import()`
- `backend/apps/core/views.py` — `ImportProductCommitView` + `StockError` handling
- `backend/apps/core/serializers.py` — `ImportCommitRequestSerializer`, `ImportCommitResponseSerializer`
- `backend/apps/core/urls.py` — mounted commit URL
- `backend/apps/core/test_import_commit_api.py` (new) — 31 tests, `pytest.mark.api`
- `docs/workflow/phase-5-import-status.md` — T-502 → approved, T-503 → review
- `docs/workflow/reports/T-503-report.md` (new) — this report

## Notes

`StockService.apply_movements(..., MovementType.OPENING)` implements the task
card's `StockService.opening_stock` concept — opening movements are applied via
the general `apply_movements` entry point with `movement_type=MovementType.OPENING`.

## Verification

All commands from `backend/`:
- `ruff check .` — passed
- `ruff format --check .` — passed
- `manage.py makemigrations --check --dry-run` — no changes
- `pytest apps/core -q` — 261 passed
- `pytest apps/core -q -k "import and commit"` — 31 passed
- `pytest common/tests/test_errors_db.py apps/stock/test_stock_rules_db.py acceptance/test_gate_docs_acceptance.py -q` — 25 passed
