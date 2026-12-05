# T-601 Report — Customers CRUD

## Summary

Implemented T-601 (Phase 6, Customers and brokers) per blueprint s07 section 7.3
(customers table), s06 sections 6.5 and 6.8 (GSTIN format / state-code match,
customer dues), and s08 section 8.5 (parties API). Depends on T-102 and T-104.

## Endpoints

- `GET/POST /api/v1/customers/` — paginated customer list with `is_active`
  filter, `search` by name/phone/alt_phone, and `ordering` (name, phone,
  created_at). Creates a customer.
- `GET/PUT/PATCH /api/v1/customers/{id}/` — customer detail and full/partial
  update. `DELETE` returns 405 `METHOD_NOT_ALLOWED` (customers are deactivated,
  never deleted).
- `POST /api/v1/customers/{id}/deactivate/` — deactivate a customer (no-op
  repeat, no new audit entry).
- `POST /api/v1/customers/{id}/activate/` — activate a customer (no-op repeat,
  no new audit entry).

All endpoints require `IsAuthenticated` (401 without a token). Trailing slashes
are enforced (`APPEND_SLASH = False`); missing-slash requests return a clean 404.
Business errors use the standard `{ code, message, fields }` format.

## Validation

- Phone: 10 digits, optional leading `+91` or `0`, normalised to 10 digits
  (`common.validators.validate_phone`).
- GSTIN: 15-character format validated (`common.validators.validate_gstin`);
  optional; normalised uppercase, spaces removed.
- GSTIN state-code match: first two GSTIN characters compared with `state_code`;
  mismatch returns a `gstin_state_code_warning` field on the serializer (a
  warning, not a block).
- `opening_balance`: `decimal.Decimal`, default `0`, must be non-negative
  (DB `CheckConstraint`).
- Name normalised (trimmed, collapsed spaces); `city`/`state`/`state_code`
  normalised on save.

## Snapshots / audit

Every create/update/deactivate/activate is recorded through `AuditService` in
the same transaction (`customer.created`, `customer.updated`,
`customer.deactivated`, `customer.activated`) with before/after JSON and actor.
`Customer.delete()` and `CustomerQuerySet.delete()` raise
`ValidationError("Customers are deactivated, never deleted.")` so ORM deletes
are blocked too.

## Invoices constraint (preemptive)

Customers with invoices cannot be deleted. Invoices do not exist yet (T-801,
phase 8), so there is no delete endpoint; deactivate-only is the removal path.
The invoice-check will be wired when invoices exist.

## Files created

- `backend/apps/parties/models.py` — `Customer` model + `CustomerQuerySet`/
  `CustomerManager` with blocked `delete()`.
- `backend/apps/parties/services.py` — `CustomerService` (create/update/
  deactivate/activate with audit) + pure `gstin_state_code_warning()`.
- `backend/apps/parties/selectors.py` — `customer_queryset()`,
  `apply_customer_filters()`, `get_customer()`.
- `backend/apps/parties/serializers.py` — `CustomerSerializer`.
- `backend/apps/parties/views.py` — `CustomerListCreateView`,
  `CustomerDetailView`, `CustomerDeactivateView`, `CustomerActivateView`.
- `backend/apps/parties/urls.py` — parties URL routes.
- `backend/apps/parties/admin.py` — `CustomerAdmin`.
- `backend/apps/parties/migrations/0001_initial.py` — `Customer` table +
  `customer_opening_balance_gte_zero` constraint.
- `backend/apps/parties/test_customer_unit.py` — pure validation unit tests
  (`pytest.mark.unit`).
- `backend/apps/parties/test_customer_db.py` — model/service DB tests
  (`pytest.mark.db`).
- `backend/apps/parties/test_customer_api.py` — endpoint API tests
  (`pytest.mark.api`).
- `docs/workflow/reports/T-601-report.md` (new) — this report.

## Files changed

- `backend/config/urls.py` — mounted `apps.parties.urls` at `/api/v1/`.
- `docs/openapi.json` — regenerated.

## Verification (from `backend/`)

- `ruff check .` — passed
- `ruff format --check .` — passed
- `manage.py makemigrations --check --dry-run` — no changes
- `manage.py spectacular --validate --fail-on-warn --format openapi-json --file ../docs/openapi.json` — passed
- `pytest apps/parties -q -k customer` — 54 passed
