# Task Report: T-404 Purchase Returns (Provisional Valuation)

- Status: review
- Agent Manager session ID: —
- Task card: docs/ai-build-task-planner.md (Phase 4, T-404)
- Depends on: T-402 (verified committed as a8dcfcd), T-403 (verified committed as 51cdfe0)

## 1. Verified project path and branch
- `git branch --show-current` → `phase-4-purchasing`
- T-401, T-402, T-403 verified complete and committed
- T-404 depends on T-402 and T-403 (purchases API, company payments/dues)

## 2. Exact files created
- `backend/apps/purchasing/return_urls.py` — `PurchaseReturnListCreateView`/`PurchaseReturnDetailView` mounted at `/api/v1/purchase-returns/` per Blueprint 8.4
- `backend/apps/purchasing/migrations/0003_purchase_return.py` — `PurchaseReturn` / `PurchaseReturnItem` models (append-only, `idempotency_key` unique, `PR` numbering)
- `backend/apps/purchasing/test_purchase_return_calc_unit.py` — unit tests for `purchase_return_line` (10 tests, `pytest.mark.unit`)
- `backend/apps/purchasing/test_purchase_return_service_db.py` — service-level DB tests (22 tests, `pytest.mark.db`)
- `backend/apps/purchasing/test_purchase_return_api.py` — API-level tests (20 tests, `pytest.mark.api`)
- `docs/workflow/reports/T-404-report.md` — this report

## 3. Exact files modified
- `backend/apps/purchasing/models.py` — added append-only `PurchaseReturn` and `PurchaseReturnItem` models (`save()`/`delete()` guards, `PR` numbering fields, GST-reversed totals)
- `backend/apps/purchasing/calc.py` — added `purchase_return_line()` + `PurchaseReturnLineResult` (GST reversed in proportion; rejects negative line figures and non-finite input)
- `backend/apps/purchasing/services.py` — added `PurchaseReturnService.create_purchase_return` (single `transaction.atomic()` wrapping company/product locks, validation, totals, create, stock movements, audit); `_provisional_return_valuation_cost()` helper (open item 13.14); `_check_money()` guards on all line and header totals; idempotency-key UUID validation; `purchase` set to the common purchase when all referenced items share one purchase, else `None`; removed unused `supplier_state`/`same_state` block. Also made `CompanyPaymentService.record_payment` compute outstanding dues as `purchases - payments - returns` so returns reduce dues.
- `backend/apps/purchasing/serializers.py` — `PurchaseReturnCreateSerializer`/`PurchaseReturnItemSerializer`/`PurchaseReturnSerializer`; reject JSON numbers for `gst_rate` and booleans for `purchase_item_id`
- `backend/apps/purchasing/views.py` — docstrings updated to `/api/v1/purchase-returns/`
- `backend/apps/purchasing/urls.py` — removed `/api/v1/purchases/returns/` (now mounted at `/api/v1/purchase-returns/`)
- `backend/config/urls.py` — added `path("api/v1/purchase-returns/", include("apps.purchasing.return_urls"))`
- `docs/openapi.json` — regenerated via `spectacular --validate --fail-on-warn` to match the generated schema
- `docs/workflow/phase-4-purchasing-status.md` — T-404 status `pending` → `review`, report path set

## 4. Summary of implementation
`PurchaseReturnService.create_purchase_return` (apps/purchasing/services.py) creates a purchase return inside one `transaction.atomic()`:
1. Validates the idempotency key (valid UUID) before taking any lock.
2. Opens `transaction.atomic()`, locks the company row with `select_for_update()`, checks `company.is_active` under the lock.
3. Locks `Product` rows ordered by `pk` with `select_for_update()` so `product.avg_buying_price` cannot go stale before `StockService.apply_movements()`.
4. Validates each item (product active/billing-ready, purchase item belongs to the product/company) and resolves figures under the lock.
5. Locks referenced `PurchaseItem` rows and enforces return quantity <= purchased minus already returned.
6. Values the return via `purchase_return_line()` (GST reversed in proportion to returned quantity) and `_provisional_return_valuation_cost()` (inventory cost of the returned purchase line; average recalculated by `apps.stock.costing.after_purchase_return` — open item 13.14). Non-referenced returns are valued at `product.avg_buying_price` with GST from `gst_rate`/`itc_eligible`.
7. Calls `_check_money()` on every line total (both branches) and on all header totals (`taxable_total`, `gst_total`, `recoverable_gst_reversed`, `non_recoverable_gst_reversed`, `total`) before `PurchaseReturn.objects.create()` so overflows return `400 VALIDATION_ERROR` instead of a PostgreSQL `DataError` (HTTP 500).
8. Numbers from the `PR` series via `next_number("PR", return_date)`; `purchase` is the common purchase when all referenced items belong to one purchase, else `None`.
9. Creates `PurchaseReturnItem` rows and `PURCHASE_RETURN` stock movements through `StockService.apply_movements()`.
10. Records one `purchase_return.created` audit entry via `AuditService` inside the same transaction.

Append-only rule honoured: `PurchaseReturn`/`PurchaseReturnItem` rows are never edited or deleted (model-level `save()`/`delete()` guards); PUT/PATCH/DELETE return 405.

Company dues are reduced by returns: `CompanyPaymentService.record_payment` computes `outstanding_dues = purchases - payments - returns`, so a payment above the reduced dues fails with `PAYMENT_EXCEEDS_DUE`.

## 5. API endpoints and request/response behavior
- `POST /api/v1/purchase-returns/` — create a purchase return. Requires `Idempotency-Key` header (valid UUID). Body: `company`, `return_date`, `reason`, `items[]` (`product_id`, `quantity` as JSON string, optional `purchase_item_id`, `unit_price`/`gst_rate`/`itc_eligible`). Returns 201 with the return (money as strings). Same key + same body replays via `@idempotent`; same key + different body → 409 `IDEMPOTENCY_KEY_REUSED`; missing/invalid key → 400. Return qty exceeding remaining → 400 `VALIDATION_ERROR`; insufficient stock → 409 `INSUFFICIENT_STOCK`; inactive company → 400; unknown/inactive product → 400; product not billing-ready → 400 `PRODUCT_NOT_BILLING_READY`; line/header total > `MAX_MONEY` → 400 `VALIDATION_ERROR`.
- `GET /api/v1/purchase-returns/` — paginated list, filter by `company`.
- `GET /api/v1/purchase-returns/{id}/` — single return detail with lines.
- `PUT`/`PATCH`/`DELETE` on any returns endpoint → 405 `METHOD_NOT_ALLOWED`.
- Unauthenticated → 401.

## 6. Business rules implemented
- Blueprint 6.9/6.10: GST reversed in proportion to the returned quantity (recoverable and non-recoverable tracked separately).
- Blueprint 6.3 / open item 13.14: provisional purchase-return valuation at the returned purchase line's inventory cost; average recalculated by StockService; when quantity reaches 0 the last average is kept.
- Blueprint 7.3 / 8.4: endpoints mounted at `/api/v1/purchase-returns/` and `/api/v1/purchase-returns/{id}/`, numbered from the `PR` series.
- Rule 9 (atomic + idempotent): single `transaction.atomic()`, `Idempotency-Key` header via `@idempotent`, `PurchaseReturn.idempotency_key` unique column as second line of defence.
- Rule 10 (audit): `purchase_return.created` audit entry via `AuditService` inside the transaction.
- Rule 14 (deactivate, never delete): append-only `save()`/`delete()` guards on `PurchaseReturn`/`PurchaseReturnItem`.
- Company dues reduced by returns (`purchases - payments - returns`), gating `PAYMENT_EXCEEDS_DUE`.
- Money returned as strings; amounts accepted as JSON strings only (no floats).

## 7. Security and authorization checks
- `IsAuthenticated` on the views (401 without authentication).
- `Idempotency-Key` header enforced by `@idempotent` (400 `IDEMPOTENCY_KEY_REQUIRED`/`IDEMPOTENCY_KEY_INVALID`; 409 `IDEMPOTENCY_KEY_REUSED` on payload mismatch).
- All error codes referenced as `common.errors` constants.
- Unknown/inactive company → 404/400, nothing written.

## 8. Database transaction and stock-service integration
- Entire creation (validation, locks, totals, return rows, stock movements, audit) runs inside a single `transaction.atomic()`; rejected requests roll back fully.
- Company row locked with `select_for_update()` inside the atomic block; `Product` rows locked ordered by `pk`; referenced `PurchaseItem` rows locked with `select_for_update()`.
- Stock changes only through `StockService.apply_movements()` (movement type `PURCHASE_RETURN`); no `Product.qty_on_hand`/`avg_buying_price` writes elsewhere.

## 9. Tests added
- `test_purchase_return_calc_unit.py` (unit, 10 tests): proportional GST reversal (recoverable/non-recoverable), full-quantity return, partial-quantity ROUND_HALF_UP, quantity > purchased / zero / negative rejected, zero line quantity rejected, negative valuation cost rejected, NaN input rejected.
- `test_purchase_return_service_db.py` (db, 22 tests): recoverable/non-recoverable GST reversal and average recalculation, dues reduction, return-exceeds-remaining rejected, insufficient stock rolled back, unknown product/inactive company rejected, duplicate idempotency key → one return, rollback on failure writes nothing, non-referenced return valued at average cost, full return to zero preserves average, stock-value exhaustion rollback, line-total overflow rejected.
- `test_purchase_return_api.py` (api, 20 tests): 401 without auth, missing/invalid idempotency key, 201 non-referenced return body shape, replay returns stored response, same key different body → 409, unknown company/product rejected, product-not-billing-ready rejected, JSON-number `gst_rate`/`quantity`/`unit_price` rejected, 405 for PUT/PATCH/DELETE, GET detail/list pagination, overflow → 400 `VALIDATION_ERROR`, nothing written/audit after rejected request.

## 10. Exact commands executed and results (from `backend/`)
- `python manage.py spectacular --validate --fail-on-warn --format openapi-json --file ../docs/openapi.json` → succeeded
- `python -m pytest apps/purchasing -q` → **136 passed** (52 purchase-return tests: 10 unit + 22 db + 20 api; no regressions in purchase/company-payment suites)
- `python -m pytest common/tests/test_errors_db.py apps/stock/test_stock_rules_db.py acceptance/test_gate_docs_acceptance.py -q` → **25 passed** (incl. `test_g_docs_01` and `test_g_docs_02`: `docs/openapi.json` matches generated schema; routes have trailing slash and require auth)
- `python -m ruff check .` → All checks passed
- `python -m ruff format --check .` → All files formatted
- `python manage.py makemigrations --check --dry-run` → No changes detected

## 11. Tests not executed and reasons
- None: unit, db, and api tests all ran via `python -m pytest apps/purchasing -q` (136 passed). Acceptance/docs gate tests (25 passed) confirm `docs/openapi.json` matches the generated schema and all routes conform.

## 12. Blueprint or architecture conflicts
- None with the blueprint. Endpoints mounted at `/api/v1/purchase-returns/` and `/api/v1/purchase-returns/{id}/` per s08 section 8.4 and s16 line 670. Removed the previous `/api/v1/purchases/returns/` mount.
- Provisional valuation rule flagged as open item 13.14 (pending accountant approval); the `_provisional_return_valuation_cost()` helper documents this and is the single replaceable valuation point.

## 13. Decisions requiring project-owner input
- None. All business rules followed the blueprint and AGENTS.md conventions.

## 14. Remaining issues
- T-405 (company ledger API) remains as a follow-up task and is still `pending`.

## 15. Done-when requirements
- Done when: purchase returns reverse GST in proportion, value at provisional inventory cost, number from `PR`, reduce company dues, and are atomic/idempotent/audited. → SATISFIED: `test_purchase_return_recoverable_reverses_gst_and_revalues_average`, `test_purchase_return_non_recoverable_reverses_non_recoverable_gst`, `test_dues_reduction_then_payment_up_to_reduced_dues`, `test_duplicate_idempotency_key_creates_one_return`, and `test_purchase_return_model_shape` verify these behaviours; the acceptance gate confirms docs/openapi.json is in sync.

The implementation is ready for independent review. Do NOT approve or commit; await project-owner review.
