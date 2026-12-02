# Gate acceptance map

Maps every Gate 2 (catalog) and Gate 3 (stock) acceptance point to the test
function that proves it. All tests live under `backend/acceptance/` with the
`acceptance` marker and run against the Django test database through the real
HTTP API.

## Gate 2 - catalog

| Point | Proves | Test function | File |
|-------|--------|---------------|------|
| g2_01 | Protection and health: health public; protected routes 401 without token and 200 with; login returns access token; wrong password generic 401 | `test_g2_01_protection_and_health` | `test_gate2_catalog_acceptance.py` |
| g2_02 | Companies: create Berger + Local, duplicate refused DUPLICATE_COMPANY_NAME, list both, deactivate/activate, repeat deactivate no-op, DELETE 405, invalid GSTIN refused empty accepted | `test_g2_02_companies` | `test_gate2_catalog_acceptance.py` |
| g2_03 | Five-field products: 201, billing_ready false, missing_for_billing exactly [...], code uppercase/trimmed, case-duplicate DUPLICATE_PRODUCT_CODE, space/dot refused, 41 chars refused | `test_g2_03_five_field_products` | `test_gate2_catalog_acceptance.py` |
| g2_04 | Search: partial code, two-terms-both, company-name word, case-insensitive, % and _ literals, long text and spaces 200, lookup?code= lowercase + unknown 404, lookup?q= at most 15 exact code first | `test_g2_04_search` | `test_gate2_catalog_acceptance.py` |
| g2_05 | GST rules: unapproved rate refused GST_RATE_NOT_APPROVED, seeded 0.00 accepted, API-approved rate accepted, API-deactivated rate refuses new product, existing product rename succeeds and shows gst_rate_inactive | `test_g2_05_gst_rules` | `test_gate2_catalog_acceptance.py` |
| g2_06 | Pack-change with real stock: change allowed before stock, refused PACK_CHANGE_NOT_ALLOWED after opening via PUT/PATCH, stock fields rejected on create/PUT/PATCH, stored values unchanged | `test_g2_06_pack_change_with_real_stock` | `test_gate2_catalog_acceptance.py` |
| g2_07 | Readiness: five not-ready active products listed with missing_for_billing, inactive only with include_inactive, summary counts (ready + not ready = active, reason counts overlap), catalog companies counts, billing_ready filter agrees | `test_g2_07_readiness` | `test_gate2_catalog_acceptance.py` |
| g2_08 | Audit trail: company.created / product.created / product.updated (before+after) / company.deactivated / company.activated, none for no-change update or repeat deactivate, no secrets in audit JSON, actor username, audit API read-only (405) | `test_g2_08_audit_trail` | `test_gate2_catalog_acceptance.py` |
| g2_09 | Decimals and extras: decimal response fields are strings, only seeded GST 0.00 at test start | `test_g2_09_decimals_and_extras` | `test_gate2_catalog_acceptance.py` |

## Gate 3 - stock

| Point | Proves | Test function | File |
|-------|--------|---------------|------|
| g3_01 | Opening stock: 201 movement + product snapshot, products API shows qty/avg, second opening 409 OPENING_NOT_ALLOWED, idempotent replay (Idempotent-Replayed, one movement + one audit), same key different body IDEMPOTENCY_KEY_REUSED, five-field product works | `test_g3_01_opening_stock` | `test_gate3_stock_acceptance.py` |
| g3_02 | Weighted-average worked example through StockService: opening 10@300 + purchase 10@400 = 350.0000/20; sell 15 -> avg 350 qty 5 cost 350; purchase 10@420 -> 396.6667/15; purchase return 4@420 -> 388.1819/11; non-recoverable GST costs 354/472 -> 413.0000 vs 350.0000 (commented "replace with the purchases API in Phase 4") | `test_g3_02_weighted_average_worked_example` | `test_gate3_stock_acceptance.py` |
| g3_03 | No negative stock: OUT larger than stock 409 INSUFFICIENT_STOCK (message names code/available/requested), nothing written, selling exactly remaining leaves 0 | `test_g3_03_no_negative_stock` | `test_gate3_stock_acceptance.py` |
| g3_04 | Adjustments: OUT codes DAMAGE/LEAKAGE/OPENED_PACK/CORRECTION/OTHER, IN codes FOUND/CORRECTION/OTHER, wrong code refused on reason_code, OTHER without note refused on note, unit_cost on OUT refused, ADJ_IN with existing avg refuses unit_cost, ADJ_IN without avg requires unit_cost and seeds average, reason text "CODE" / "CODE: note" | `test_g3_04_adjustments` | `test_gate3_stock_acceptance.py` |
| g3_05 | Movements list: signed quantity/qty_after/avg_cost_after, filters product/product_code/company/movement_type/direction/date_from/date_to, ordering asc/desc, invalid ordering 400, detail 200/404, POST/PUT/PATCH/DELETE 405 | `test_g3_05_movements_list` | `test_gate3_stock_acceptance.py` |
| g3_06 | Ledger integrity: product row equals last movement qty/avg, verify_product_ledger ok for every product, corrupted row (raw SQL update inside transaction) reported as mismatch, nothing written by the check | `test_g3_06_ledger_integrity` | `test_gate3_stock_acceptance.py` |
| g3_07 | Append-only: raw SQL UPDATE/DELETE on stock_stockmovement and core_auditlog rejected by triggers, API exposes no update/delete route for movements (405) | `test_g3_07_append_only` | `test_gate3_stock_acceptance.py` |
| g3_08 | Stock fields protected: products API rejects stock fields on create/PUT/PATCH, service update cannot overwrite stock written by another copy | `test_g3_08_stock_fields_protected` | `test_gate3_stock_acceptance.py` |
| g3_09 | Untracked and inactive: untracked refused 409 STOCK_NOT_TRACKED on opening and adjustment, inactive accepted for adjustment | `test_g3_09_untracked_and_inactive` | `test_gate3_stock_acceptance.py` |
| g3_10 | Last-unit concurrency through the API: TransactionTestCase, 6 real threads each closes its connection, distinct Idempotency-Keys, stock 3 each OUT 1 -> exactly 3x201 and 3x409, final qty 0, never negative, product row equals last movement, verify_product_ledger ok | `TestLastUnitConcurrency.test_g3_10_last_unit_concurrency_through_api` | `test_gate3_stock_acceptance.py` |
| g3_11 | Audit trail for stock: exactly one stock.opening_recorded and one stock.adjustment_recorded per call with before/after qty+avg, none for rejected requests, no secrets | `test_g3_11_audit_trail_for_stock` | `test_gate3_stock_acceptance.py` |
| g3_12 | Money format: quantity/cost fields are strings, JSON numbers in request rejected 400 on field, future movement_date refused FUTURE_DATE_NOT_ALLOWED, past date accepted no ledger reorder | `test_g3_12_money_format` | `test_gate3_stock_acceptance.py` |

## Gate docs

| Point | Proves | Test function | File |
|-------|--------|---------------|------|
| g_docs_01 | spectacular validate --fail-on-warn passes; every route under /api/v1/companies/, /api/v1/products/, /api/v1/catalog/, /api/v1/stock/ in generated schema; docs/openapi.json equals freshly generated schema (JSON) | `test_g_docs_01_spectacular_schema_matches_openapi` | `test_gate_docs_acceptance.py` |
| g_docs_02 | every route under /api/v1/ ends with a slash and requires authentication except health, login, refresh | `test_g_docs_02_routes_slash_and_auth` | `test_gate_docs_acceptance.py` |

## Files

- `backend/testsupport/acceptance_helpers.py` - login helper, API builders (company/product/GST rate/opening/adjustment), `new_idempotency_key()`, `audit_entries(action)`, `movement_rows(product_id)`.
- `backend/acceptance/test_gate2_catalog_acceptance.py` - g2_01..g2_09.
- `backend/acceptance/test_gate3_stock_acceptance.py` - g3_01..g3_12.
- `backend/acceptance/test_gate_docs_acceptance.py` - g_docs_01, g_docs_02.

## Conventions followed

- One marker per file: `pytestmark = pytest.mark.acceptance`.
- Every test creates its own data through the real API; no cross-test dependency.
- No `force_authenticate`; login via POST /api/v1/auth/login/ with a secrets-generated password.
- No absolute paths; docs path built from `settings.BASE_DIR`; Windows and Linux safe.
- Each file under 600 lines; no skipped tests.
