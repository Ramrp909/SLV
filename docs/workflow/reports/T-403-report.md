# Task Report: T-403 Company Payments and Dues

- Status: review
- Agent Manager session ID: —
- Task card: docs/ai-build-task-planner.md (Phase 4, T-403)
- Depends on: T-402 (verified committed as a8dcfcd), T-103, T-105, T-201 (verified present)

## 1. Verified project path and branch
- `git branch --show-current` → `phase-4-purchasing`
- `git status --short --branch` → clean before starting (only a8dcfcd T-402 commit)
- T-401, T-402 verified complete and committed
- T-103 (`next_number` in `apps/core/services.py`), T-105 (idempotency in `apps/core/idempotency.py`), T-201 (Companies in `apps/catalog/models.py`) verified present

## 2. Exact files created
- `backend/apps/purchasing/migrations/0002_company_payment.py` — migration for the `CompanyPayment` model
- `backend/apps/purchasing/test_company_payment_service_db.py` — service-level DB tests (`pytest.mark.db`, 17 tests incl. TransactionTestCase)
- `backend/apps/purchasing/test_company_payment_api.py` — API-level tests (`pytest.mark.api`, 20 tests)
- `docs/workflow/reports/T-403-report.md` — this report

## 3. Exact files modified
- `backend/apps/purchasing/models.py` — added `CompanyPayment` model (append-only, nullable `purchase`, `idempotency_key` unique, amount/payment_date/mode/reference/note); added `save()`/`delete()` append-only guards
- `backend/apps/purchasing/services.py` — added `CompanyPaymentError` and `CompanyPaymentService.record_payment` (atomic, idempotent, PAYMENT_EXCEEDS_DUE guard, oldest-unpaid-first split, audit entry); `select_for_update()` moved inside `transaction.atomic()`; input hardening for non-finite/oversized amount and invalid UUID key
- `backend/apps/purchasing/api_errors.py` — added `company_payment_error_response`; `PAYMENT_EXCEEDS_DUE` added to `_BUSINESS_CODES`
- `backend/apps/purchasing/serializers.py` — added `CompanyPaymentCreateSerializer` (strict decimal-string amount) and `CompanyPaymentSerializer` (read-only)
- `backend/apps/catalog/views.py` — added `CompanyPaymentView` (POST `/api/v1/companies/{id}/payments/`, `@idempotent`, `IsAuthenticated`); added explicit 405 handlers for GET/PUT/PATCH/DELETE
- `backend/apps/catalog/urls.py` — added `companies/<int:pk>/payments/` route
- `docs/openapi.json` — regenerated via `spectacular --validate --fail-on-warn` to match generated schema
- `docs/workflow/phase-4-purchasing-status.md` — T-403 status `pending` → `review`, report path set

## 4. Summary of implementation
`CompanyPaymentService.record_payment` (apps/purchasing/services.py) records a company payment inside one `transaction.atomic()`:
1. Validates amount (finite, > 0, within `MAX_MONEY`) and idempotency key (valid UUID) before taking any lock.
2. Opens `transaction.atomic()`, then locks the company row with `select_for_update()` to serialise concurrent payments; checks `company.is_active` under the lock.
3. Computes outstanding dues as `sum(purchase.grand_total) - sum(company_payment.amount)` (no stored dues column — per AGENTS.md rule context).
4. Rejects with `PAYMENT_EXCEEDS_DUE` if `amount > outstanding_dues`.
5. Splits the amount across the oldest unpaid purchases (ordered by `purchase_date`, then `id`), locking their rows with `select_for_update()`, creating one `CompanyPayment` allocation row per purchase, and updating each purchase's `paid_amount` and `payment_status` (UNPAID/PARTIAL/PAID).
6. Each allocation row gets a deterministic `idempotency_key` derived from the caller's key via `uuid.uuid5` (second line of defence; `@idempotent` decorator is the first).
7. Records one `company_payment.created` audit entry via `AuditService` with `outstanding_dues_before`/`outstanding_dues_after` in `after_json`.

Append-only rule honoured: `CompanyPayment` rows are never edited or deleted (model-level `save()`/`delete()` guards); corrections are new rows. PUT/PATCH/DELETE return 405 on the payments endpoint.

## 5. API endpoints and request/response behavior
- `POST /api/v1/companies/{id}/payments/` — record a company payment. Requires `Idempotency-Key` header (valid UUID). Body: `amount` (JSON string), `payment_date`, `mode` (CASH/UPI/CARD/BANK/CHEQUE), `reference`, `note`. Returns 201 with the list of allocation rows (money as strings). Same key + same body replays via `@idempotent`; same key + different body → 409 `IDEMPOTENCY_KEY_REUSED`. Missing/invalid key → 400. Amount above outstanding dues → 400 `PAYMENT_EXCEEDS_DUE`. Non-string/zero/negative/oversized amount → 400 `VALIDATION_ERROR`. Invalid mode or oversized reference → 400 `VALIDATION_ERROR`.
- `GET`/`PUT`/`PATCH`/`DELETE` on `/api/v1/companies/{id}/payments/` → 405 `METHOD_NOT_ALLOWED`.
- Unauthenticated → 401. Unknown company → 404 `NOT_FOUND`. Inactive company → 400 `VALIDATION_ERROR`.

## 6. Business rules implemented
- Rule 11 (no overpayments): `PAYMENT_EXCEEDS_DUE` when payment exceeds computed outstanding dues.
- Rule 9 (atomic + idempotent): single `transaction.atomic()`, `Idempotency-Key` header via `@idempotent`, `CompanyPayment.idempotency_key` unique column as second line of defence.
- Rule 10 (audit): `company_payment.created` audit entry via `AuditService` inside the same transaction.
- Company dues computed as purchases minus payments (no stored dues column), per AGENTS.md rule context and blueprint s15.5.
- Payment split across oldest unpaid purchases first (by `purchase_date`, then `id`).
- Updates `paid_amount` and `payment_status` on each affected purchase.
- Money returned as strings; amounts accepted as JSON strings only (no floats).
- Amount bounded (max 10 integer digits, 2 decimals) to avoid `DECIMAL(12,2)` overflow.

## 7. Security and authorization checks
- `IsAuthenticated` on the view (401 without authentication).
- `Idempotency-Key` header enforced by `@idempotent` (400 `IDEMPOTENCY_KEY_REQUIRED`/`IDEMPOTENCY_KEY_INVALID`; 409 `IDEMPOTENCY_KEY_REUSED` on payload mismatch).
- All error codes referenced as `common.errors` constants.
- `PAYMENT_EXCEEDS_DUE` mapped to HTTP 400 in `api_errors.py`.
- Unknown/inactive company → 404/400, nothing written.

## 8. Database transaction and stock-service integration
- Entire creation (dues computation, allocation rows, purchase updates, audit) runs inside a single `transaction.atomic()`; rejected requests roll back fully.
- Company row locked with `select_for_update()` inside the atomic block; unpaid purchase rows locked with `select_for_update()` to prevent concurrent double-allocation.
- No stock fields are touched (payments don't affect stock); `CompanyPayment` is independent of `StockService`.

## 9. Tests added
- `test_company_payment_service_db.py` (db, 17 tests): full payment marks PAID, partial payment marks PARTIAL, split across oldest purchases first, multi-date split orders by `purchase_date` first, `PAYMENT_EXCEEDS_DUE` rejection, zero/negative amount rejected, inactive company rejected, nothing written after rejected request, outstanding dues decreases after payment, duplicate idempotency key → one allocation, reference/mode/note stored, audit entry records `outstanding_dues_before`/`outstanding_dues_after`, `TransactionTestCase` calling `record_payment` directly with no outer transaction proves `select_for_update()` works inside `record_payment`'s own `transaction.atomic()`.
- `test_company_payment_api.py` (api, 20 tests): 401 without auth, missing/invalid idempotency key, 201 full payment body shape, 201 partial payment, split across multiple purchases, `PAYMENT_EXCEEDS_DUE` rejected, replay returns stored response, same key different body → 409, unknown company → 404, non-string amount → 400, 405 for GET/PUT/PATCH/DELETE, inactive company → 400, zero/negative/oversized amount → 400, oversized reference → 400, invalid mode → 400.

## 10. Exact commands executed and results (from `backend/`)
- `python manage.py spectacular --validate --fail-on-warn --format openapi-json --file ../docs/openapi.json` → succeeded
- `python -m pytest apps/purchasing -q` → **92 passed**
- `python -m pytest apps/catalog -q` → **276 passed** (no regressions from catalog views/URLs changes)
- `python -m pytest common/tests/test_errors_db.py apps/stock/test_stock_rules_db.py acceptance/test_gate_docs_acceptance.py -q` → **25 passed** (incl. `test_g_docs_01` and `test_g_docs_02`)
- `python -m ruff check .` → All checks passed
- `python -m ruff format --check .` → All files formatted
- `python manage.py makemigrations --check --dry-run` → No changes detected

## 11. Tests not executed and reasons
- None: unit, db, and api tests all ran via `python -m pytest apps/purchasing -q` (92 passed). Catalog suite (276 passed) confirms no regressions. Acceptance/docs gate tests (25 passed) confirm `docs/openapi.json` matches the generated schema.

## 12. Blueprint or architecture conflicts
- None with the blueprint. The `CompanyPayment` model matches s07/s15.5 (`company_payments`: company, purchase optional, amount, date, mode, reference, note). The endpoint `/api/v1/companies/{id}/payments/` matches s08 section 8.3.
- The view lives in `apps/catalog` (where the companies resource is mounted at `/api/v1/companies/`) while the model/service/serializer live in `apps/purchasing` (business logic about purchase dues). Catalog → Purchasing import is acyclic.
- One design flagged in the task card ("assumption: same rule as customers; flag any conflict"): `PAYMENT_EXCEEDS_DUE` matches the customer rule (s06 6.8) — no conflict found.

## 13. Decisions requiring project-owner input
- None. All business rules followed the blueprint and AGENTS.md conventions.

## 14. Remaining issues
- None. T-404 (purchase returns) and T-405 (company ledger API) remain as follow-up tasks.

## 15. Done-when requirements
- Done when: "dues and statuses are right after partial and full payments." → SATISFIED: `test_full_payment_marks_purchase_paid` and `test_partial_payment_marks_purchase_partial` (db) plus `test_success_201_full_payment` and `test_success_201_partial_payment` (api) verify `paid_amount`, `payment_status`, computed outstanding dues, and allocation split after partial and full payments.

The implementation is ready for independent review. Do NOT approve or commit; await project-owner review.
