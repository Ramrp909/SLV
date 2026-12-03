# Task Report: T-402 Purchases Create API

- Status: review
- Agent Manager session ID: —
- Task card: docs/ai-build-task-planner.md (Phase 4, T-402)
- Depends on: T-401, T-103, T-105, T-201 (all verified complete)

## 1. Verified project path and branch
- `git rev-parse --show-toplevel` → `E:\ram\Inventory Management\project-starter-kit`
- `git branch --show-current` → `phase-4-purchasing`
- `git worktree list` → no worktrees
- `git status --short --branch` → clean before starting; only T-402 files changed/added
- T-401 verified committed with green CI (calc.py + 25 unit tests)
- T-103 (`next_number`), T-105 (idempotency), T-201 (Companies) verified present in `apps/core` / `apps/catalog`

## 2. Exact files created
- `backend/apps/purchasing/migrations/0001_initial.py` — migration for the two models
- `backend/apps/purchasing/services.py` — `PurchaseService.create_purchase` + `PurchaseError`
- `backend/apps/purchasing/serializers.py` — request/response serializers (strict decimal strings)
- `backend/apps/purchasing/views.py` — `PurchaseListCreateView`, `PurchaseDetailView`
- `backend/apps/purchasing/urls.py` — `""` and `"<int:pk>/"` routes
- `backend/apps/purchasing/api_errors.py` — error mapping for `PurchaseError`/`StockError`
- `backend/apps/purchasing/test_purchase_service_db.py` — DB tests (`pytest.mark.db`)
- `backend/apps/purchasing/test_purchase_create_api.py` — API tests (`pytest.mark.api`)
- `docs/workflow/reports/T-402-report.md` — this report

## 3. Exact files modified
- `backend/apps/purchasing/models.py` — replaced empty placeholder with `Purchase`/`PurchaseItem` (pre-existed from T-003; modified, not created)
- `backend/apps/purchasing/views.py` — replaced empty placeholder with the two views
- `backend/config/urls.py` — added `path("api/v1/purchases/", include("apps.purchasing.urls"))`
- `docs/workflow/phase-4-purchasing-status.md` — T-402 status `pending` → `review`, report path set
- `docs/openapi.json` — regenerated via `spectacular --validate --fail-on-warn` to match the generated schema (gate test `test_g_docs_01`)

## 4. Summary of implementation
Implemented the Purchases Create API (T-402) consistently with the existing Django architecture (thin views, logic in services; models/services/serializers/selectors/urls/tests layout).

`PurchaseService.create_purchase` (apps/purchasing/services.py:34) creates a purchase inside one `transaction.atomic()`:
1. Validates the company and every product (active; billing-ready for GST only = active approved GST rate + HSN code; selling price not required for a purchase).
2. Computes per-line GST/inventory cost via the pure T-401 `calc.purchase_line` / `calc.purchase_totals` (reused, not re-implemented).
3. Generates the purchase number via `next_number("PUR")` inside the transaction.
4. Creates the `Purchase` header with stored header totals (taxable/CGST/SGST/IGST/recoverable/non-recoverable/grand total).
5. For each line, records a `PURCHASE` stock movement exclusively through `StockService.apply_movements` at the line's `inventory_cost_per_unit`, and snapshots `avg_before`/`avg_after` onto the `PurchaseItem`.
6. Records one `purchase.created` audit entry via `AuditService`.
7. Company dues are computed as purchases minus company payments (no stored dues column on `Company` — see T-403); creating the purchase increases the computed dues.

Append-only rule honoured: PUT/PATCH/DELETE return 405; corrections are returns/new rows (T-404).

## 5. API endpoints and request/response behavior
- `POST /api/v1/purchases/` — create a purchase. Requires `Idempotency-Key` header (valid UUID). Body: company, supplier_invoice_no, supplier_state, purchase_date, notes, items[{product_id, quantity, unit_price, gst_rate?, itc_eligible?}]. Returns 201 with the purchase (money as strings). Same key + same body replays the stored response; same key + different body → 409 `IDEMPOTENCY_KEY_REUSED`. Missing/invalid key → 400.
- `GET /api/v1/purchases/` — paginated list (`page`/`page_size`), optional `company` filter and `ordering`.
- `GET /api/v1/purchases/{id}/` — single purchase detail with nested items; 404 `NOT_FOUND` if absent.
- Unauthenticated → 401. PUT/PATCH/DELETE → 405. Validation failures → standard `{"code","message","fields"}` body with 400 (or 409 for stock rules such as `STOCK_NOT_TRACKED`).

## 6. Business rules implemented
- Atomic, idempotent creation (Idempotency-Key; `Purchase.idempotency_key` unique column as second line of defense).
- Purchase number server-generated via `next_number('PUR')` inside the transaction (blueprint 6.11).
- Products billing-ready for GST only: active approved GST rate + HSN code; selling price not required (a purchase does not need a selling price).
- Product-wise GST from approved `GstRate` rows; no hard-coded GST rate/HSN.
- Per-line taxable value, CGST/SGST or IGST (same-state vs interstate from supplier_state vs shop state_code), recoverable vs non-recoverable GST, inventory cost per unit (q4), line total — all via T-401 `calc` and stored per line.
- Recoverable GST excluded from inventory cost; non-recoverable GST included (blueprint 6.10).
- Stock/inventory cost (qty_on_hand, avg_buying_price, last_buying_price) change ONLY through `StockService`; every weighted-average update goes through the stock engine.
- Header totals stored separately per line (blueprint 7.3 snapshots); issued purchases never altered by later product changes.
- Money returned as strings (`COERCE_DECIMAL_TO_STRING`); quantities/prices accepted as JSON strings only (no floats), matching the stock API convention.
- Quantity (max 7 integer digits, 3 decimals) and unit price (max 10 integer digits, 2 decimals) bounded; line and header totals validated against `Decimal(12, 2)` capacity (`MAX_MONEY`) so overflow returns `400 VALIDATION_ERROR` instead of a database `DataError` (HTTP 500).

## 7. Security and authorization checks
- `IsAuthenticated` on both views (401 without authentication).
- `Idempotency-Key` header enforced by `@idempotent` (400 `IDEMPOTENCY_KEY_REQUIRED`/`IDEMPOTENCY_KEY_INVALID`; 409 `IDEMPOTENCY_KEY_REUSED` on payload mismatch).
- All error codes referenced as `common.errors` constants (no string literals outside `common/errors.py` — `test_no_error_code_string_literals_outside_errors_module` passes).
- PurchaseError → 400 (business codes `PRODUCT_NOT_BILLING_READY`, `GST_RATE_NOT_APPROVED`, `VALIDATION_ERROR`) or 409 (`STOCK_NOT_TRACKED`); StockError mapped the same way.
- Unknown/inactive company or product → 400, nothing written.

## 8. Database transaction and stock-service integration
- Entire creation (number, header, line items, stock movements, audit) runs inside a single `transaction.atomic()`; rejected requests roll back fully (no purchase, no movement, no audit).
- `next_number` and `StockService.apply_movements` are invoked inside the transaction (nested savepoints); a rolled-back purchase rolls the serial number back too.
- Stock mutations only via `StockService.apply_movements` (row-locked, fixed product order); `Product.qty_on_hand`/`avg_buying_price`/`last_buying_price` are never written directly.

## 9. Tests added
- `test_purchase_service_db.py` (db, 15 tests): recoverable/non-recoverable average update, `avg_before`/`avg_after`, IGST split, tax stored separately per line and header, not-billing-ready/inactive/unknown product/company rejection, duplicate idempotency key → one purchase, rollback on invalid item, unapproved GST rate rejection, **zero GST rate (nil-rated) purchase succeeds**, **product without selling price is purchasable**, **rollback on `StockService` failure (STOCK_NOT_TRACKED) with PUR number series unchanged**, empty items rejected, inactive company rejected.
- `test_purchase_create_api.py` (api, 19 tests): 401, 405, missing/invalid idempotency key, 201 body shape (stock + average updated, audit entry, money as strings), replay, same-key-different-body, unknown company/product, not-billing-ready, JSON-number quantity rejection (clean `fields["items"]` text), detail/404, paginated list + company filter, nothing written after a rejected request, **zero GST rate API purchase**, **selling_price=None purchasable via API**, **StockService failure rolls back via API (409 STOCK_NOT_TRACKED)**, **supplier_invoice_no/supplier_state > 100 chars → 400**, **unit_price overflow (> Decimal(12,2)) → 400**.

## 10. Exact commands executed and results (from `backend/`)
- `python -m pytest apps/purchasing -q` → **59 passed** (incl. 25 pre-existing T-401 calc tests)
- `python -m pytest common/tests/test_errors_db.py apps/stock/test_stock_rules_db.py acceptance/test_gate_docs_acceptance.py -q` → passed
- `python -m pytest -q` (full suite) → **943 passed**
- `python -m ruff check .` → All checks passed
- `python -m ruff format --check .` → 207 files already formatted
- `python manage.py makemigrations --check --dry-run` → No changes detected
- `python manage.py spectacular --validate --fail-on-warn --format openapi-json --file docs/openapi.json` → succeeded (no warnings)

## 11. Tests not executed and reasons
- None: unit, db, api, concurrency and acceptance tests all ran via `python -m pytest -q` (943 passed). No PostgreSQL/environment restriction; the configured PostgreSQL test database was used.

## 12. Blueprint or architecture conflicts
- None with the blueprint. One docs artifact required regeneration: `docs/openapi.json` previously carried a purchases section (`purchases_partial_update`, `purchases_destroy`) that did not match the append-only scope (rule 8: purchases are never edited/deleted; T-402 exposes GET/POST list and GET detail only). It was regenerated to match the generated schema so `test_g_docs_01` passes.
- No unresolved accountant/owner decisions were changed.

## 13. Decisions requiring project-owner input
- None. All business rules followed the blueprint and confirmed conventions.

## 14. Remaining issues
- None.

## 15. Done-when requirements
- Done when: "a purchase updates stock, average, dues and the audit log in one transaction." → SATISFIED: `test_create_purchase_recoverable_updates_stock_and_average` (db) and `test_success_201_body_shape` (api) verify stock (`qty_on_hand`), weighted average (`avg_buying_price`), the purchase record (computed dues), `PurchaseItem.avg_before`/`avg_after`, the `PURCHASE` StockMovement, and the `purchase.created` audit entry — all in one atomic transaction.

The implementation is ready for independent review. Do NOT approve or commit; await desktop/Antigravity review.
