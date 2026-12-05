# Task Report: T-602 Brokers

- Status: review
- Agent Manager session ID: —
- Files created: `backend/apps/parties/migrations/0002_broker_and_more.py`, `backend/apps/parties/test_broker_api.py`, `backend/apps/parties/test_broker_db.py`, `backend/apps/parties/test_broker_unit.py`, `docs/workflow/reports/T-602-report.md`
- Files changed: `backend/apps/parties/admin.py`, `backend/apps/parties/models.py`, `backend/apps/parties/selectors.py`, `backend/apps/parties/serializers.py`, `backend/apps/parties/services.py`, `backend/apps/parties/urls.py`, `backend/apps/parties/views.py`, `docs/openapi.json`, `docs/workflow/phase-6-parties-status.md`
- Commands run: `ruff check .`, `ruff format --check .`, `manage.py makemigrations --check --dry-run`, `manage.py spectacular --validate --fail-on-warn --format openapi-json --file ../docs/openapi.json`, `pytest apps/parties -q -k broker`, `pytest apps/parties -q -k customer`, `pytest common/tests/test_errors_db.py acceptance/test_gate_docs_acceptance.py -q`, `pytest common/tests/test_openapi_db.py -k "not export_openapi" -q` — results: all passed
- Test results: 48 passed (broker), 54 passed (customer), 3 passed (errors+gate), 5 passed (openapi db)
- Blueprint conflicts: none
- Decisions (record in docs/decisions.md if any): Broker `default_commission_percent` resolved from `AppSettings.get_settings().commission_default_percent` on create when omitted/null; explicit null rejected on update with field-level validation error
- Ready for review: yes

## Summary

Implemented T-602 (Phase 6, Customers and brokers) — Brokers CRUD per blueprint s07 section 7.3 (brokers table), s06 section 6.7 (broker commission), and s08 section 8.5 (parties API). Depends on T-102 and T-104.

## Endpoints

- `GET/POST /api/v1/brokers/` — paginated broker list with `is_active` filter, `search` by name/phone, and `ordering` (name, phone, created_at). Creates a broker.
- `GET/PUT/PATCH /api/v1/brokers/{id}/` — broker detail and full/partial update. `DELETE` returns 405 `METHOD_NOT_ALLOWED` (brokers are deactivated, never deleted).
- `POST /api/v1/brokers/{id}/deactivate/` — deactivate a broker (no-op repeat, no new audit entry).
- `POST /api/v1/brokers/{id}/activate/` — activate a broker (no-op repeat, no new audit entry).

All endpoints require `IsAuthenticated` (401 without a token). Trailing slashes enforced (`APPEND_SLASH = False`); missing-slash returns clean 404. Business errors use the standard `{ code, message, fields }` format.

## Commission percent resolution

- `Broker.default_commission_percent` model field keeps `default=Decimal("10.00")` as ORM fallback.
- `BrokerSerializer.default_commission_percent` is declared `required=False, allow_null=True` so DRF does not inject the model default before create/service runs.
- On create, omitted or `null` `default_commission_percent` is resolved from `AppSettings.get_settings().commission_default_percent` in `BrokerSerializer.create()`.
- On update (`PUT`/`PATCH` where `self.instance is not None`), explicit `default_commission_percent: null` is rejected with a field-level `ValidationError` (no fall-through to DB `IntegrityError`).
- Range check: 0–100 enforced via field validator + DB `CheckConstraint` (`broker_default_commission_percent_0_to_100`).

## Snapshots / audit

Every create/update/deactivate/activate recorded through `AuditService` in the same transaction (`broker.created`, `broker.updated`, `broker.deactivated`, `broker.activated`) with before/after JSON and actor. `Broker.delete()` and `BrokerQuerySet.delete()` raise `ValidationError("Brokers are deactivated, never deleted.")`.

## Files created

- `backend/apps/parties/migrations/0002_broker_and_more.py` — `Broker` table + `broker_default_commission_percent_0_to_100` constraint (only `is_active` index; no duplicate phone index)
- `backend/apps/parties/test_broker_unit.py` — pure validation unit tests (`pytest.mark.unit`)
- `backend/apps/parties/test_broker_db.py` — model/service DB tests (`pytest.mark.db`)
- `backend/apps/parties/test_broker_api.py` — endpoint API tests (`pytest.mark.api`)
- `docs/workflow/reports/T-602-report.md` (new) — this report

## Files changed

- `backend/apps/parties/models.py` — added `Broker` model + blocked `delete()`; removed duplicate `phone` index
- `backend/apps/parties/services.py` — added `BrokerService` (create/update/deactivate/activate with audit)
- `backend/apps/parties/selectors.py` — added `broker_queryset()`, `apply_broker_filters()`, `get_broker()`
- `backend/apps/parties/serializers.py` — added `BrokerSerializer` with `default_commission_percent` field, null rejection on update, AppSettings resolution on create
- `backend/apps/parties/views.py` — added `BrokerListCreateView`, `BrokerDetailView` (DELETE→405), `BrokerDeactivateView`, `BrokerActivateView`
- `backend/apps/parties/urls.py` — added broker routes at `/api/v1/brokers/`
- `backend/apps/parties/admin.py` — registered `BrokerAdmin`
- `docs/openapi.json` — regenerated
- `docs/workflow/phase-6-parties-status.md` — T-602 → `review`

## Verification (from `backend/`)

- `ruff check .` — passed
- `ruff format --check .` — passed
- `manage.py makemigrations --check --dry-run` — no changes
- `manage.py spectacular --validate --fail-on-warn --format openapi-json --file ../docs/openapi.json` — passed
- `pytest apps/parties -q -k broker` — 48 passed
- `pytest apps/parties -q -k customer` — 54 passed (no regressions)
- `pytest common/tests/test_errors_db.py acceptance/test_gate_docs_acceptance.py -q` — 3 passed
- `pytest common/tests/test_openapi_db.py -k "not export_openapi" -q` — 5 passed
