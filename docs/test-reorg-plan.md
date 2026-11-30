# Test reorganisation plan (T-TEST-01, move-only)

**Baseline:** `backend/tools/test_reorg_baseline.json` total = **661 tests** (pytest collected via `testpaths` = `apps common backend/acceptance`). Script: `backend/tools/test_reorg_check.py` (baseline/verify modes).

**Constraint:** move-only. No test body/name/class/base/parameter/decorator/assertion/string-literal changes. No test added/removed/merged/renamed/skipped. No application/migration/serializer/view/URL/setting/dependency changes. `docs/openapi.json` must not change. Files stay in their current package directory. `apps/core/test_urls.py` is NOT touched (follow-up).

## Kind rules applied
- `TransactionTestCase` or threads → **concurrency**
- `self.client` / `APIClient` calling URLs → **api** (a class mixing kinds is assigned ONE kind and flagged)
- needs DB, no HTTP → **db**
- no database at all, demonstrably passes without DB → **unit** (flagged for verify, since classes are `TestCase`-based)
- acceptance → only `test_gate2_acceptance.py` (not present; no action)

Every new file gets one module-level `pytestmark = pytest.mark.<kind>` (+ `import pytest` where needed). Each new file starts with the legacy file's full import block; unused imports are removed later only via `ruff check --select F401 --fix` on the new files.

## 1. Inventory: every test file under apps/ and common/

| File | Lines | Tests | Status / proposed action |
|------|-------|-------|--------------------------|
| `apps/accounts/tests.py` | 484 | 30 | LEGACY — split into db + api |
| `apps/analytics/tests.py` | 1 | 0 | EMPTY — delete |
| `apps/billing/tests.py` | 1 | 0 | EMPTY — delete |
| `apps/catalog/tests.py` | 1408 | 139 | LEGACY — split into api + unit + db |
| `apps/catalog/test_catalog_api.py` | 758 | 46 | Already standard-named, single-kind (api) — add `pytestmark.api` only |
| `apps/catalog/test_products_api.py` | 1272 | 91 | Already standard-named, single-kind (api) — add `pytestmark.api` only |
| `apps/commissions/tests.py` | 1 | 0 | EMPTY — delete |
| `apps/core/tests.py` | 2414 | 116 | LEGACY — split into db + api + concurrency + unit |
| `apps/core/test_audit.py` | 788 | 46 | Already standard-named but MIXED kinds — split into db + concurrency + api |
| `apps/core/test_urls.py` | 267 | 0 | NOT TOUCHED — test-only URL config via override_settings; follow-up |
| `apps/finance/tests.py` | 1 | 0 | EMPTY — delete |
| `apps/hr/tests.py` | 1 | 0 | EMPTY — delete |
| `apps/parties/tests.py` | 1 | 0 | EMPTY — delete |
| `apps/purchasing/tests.py` | 1 | 0 | EMPTY — delete |
| `apps/stock/tests.py` | 1 | 0 | EMPTY — delete |
| `apps/stock/test_stock_service.py` | 1478 | 79 | Already standard-named but MIXED kinds + no marker — split into unit + db + concurrency |
| `apps/stock/test_costing_concurrency.py` | 131 | 2 | Already standard + marker + single-kind (concurrency) — keep |
| `apps/stock/test_costing_db.py` | 426 | 22* | Already standard + marker + single-kind (db) — keep (*19 defs + 3 parametrized variants) |
| `apps/stock/test_costing_limits_db.py` | 155 | 6 | Already standard + marker + single-kind (db) — keep |
| `apps/stock/test_costing_unit.py` | 208 | 26 | Already standard + marker + single-kind (unit) — keep |
| `apps/stock/test_stock_no_float_unit.py` | 64 | 1 | Already standard + marker + single-kind (unit) — keep |
| `common/tests/test_api_conventions.py` | 112 | 9 | single-kind (api) — add `pytestmark.api` |
| `common/tests/test_errors.py` | 53 | 1 | single-kind (unit, pure scan) — add `pytestmark.unit`, flag verify |
| `common/tests/test_exceptions.py` | 195 | 13 | single-kind (unit, pure handler tests) — add `pytestmark.unit`, flag verify |
| `common/tests/test_money.py` | 92 | 21 | single-kind (unit) — add `pytestmark.unit` |
| `common/tests/test_openapi.py` | 112 | 6 | single-kind (db, mgmt commands/schema) — add `pytestmark.db` |
| `common/tests/test_pagination.py` | 57 | 7 | single-kind (unit, paginator directly) — add `pytestmark.unit`, flag verify |

Empty `tests.py` files contain only `# Create your tests here.` — 0 tests, delete after verify proves nothing lost.
`apps/catalog/test_gate2_acceptance.py` is referenced in the task but does not exist in the tree — nothing to do.
`backend/acceptance/` contains only `__init__.py` — no acceptance test files exist.
`testsupport/test_testsupport_db.py` is outside `apps/`/`common/` (not in `testpaths`) — out of scope, left alone.

## 2. Per-legacy-file splits (classes → target file, kind, counts)

### apps/accounts/tests.py (30 tests → 30)
| Target file | Kind | Classes | Count |
|-------------|------|---------|-------|
| `apps/accounts/test_auth_api.py` | api | TestAuthEndpoints, TestAuthEndpointsProduction | 24 + 1 = 25 |
| `apps/accounts/test_accounts_db.py` | db | TestCreateOwnerCommand, TestLoginAttemptModel | 3 + 2 = 5 |
Total = 30 ✓

### apps/catalog/tests.py (139 tests → 139)
| Target file | Kind | Classes | Count |
|-------------|------|---------|-------|
| `apps/catalog/test_company_api.py` | api | TestCompanyCreate, TestCompanyList, TestCompanyDetail, TestCompanyDeactivateActivate, TestCompanyAudit, TestCompanyAuthentication | 9+7+7+5+4+1 = 33 |
| `apps/catalog/test_validators_unit.py` | unit | TestValidators | 7 |
| `apps/catalog/test_products_db.py` | db | TestProductRequiredFields, TestProductCode, TestProductLabels, TestProductPackSizeAndUnit, TestProductPricesAndGst, TestProductBillingReady, TestProductHsn, TestProductMinStock, TestProductStockFieldsReadOnly, TestProductCustomFields, TestProductDisplayName, TestProductDuplicateVariants, TestProductDeactivate, TestProductDbConstraints, TestProductPrecision, TestCompanyService, TestProductActivateDeactivateNoAudit | 2+9+6+6+8+5+5+2+2+4+4+5+4+21+3+11+2 = 99 |
Total = 33 + 7 + 99 = 139 ✓
- Helpers `_auth_client`, `_company_payload`, `User`, `LIST_URL` used only by the api file → stay in `test_company_api.py`. `_ProductMixin`, `_FakeRequest` used only by the db file → stay in `test_products_db.py`. No cross-file helper sharing → no `testsupport/legacy_catalog.py` needed.
- `test_products_db.py` (~900 lines of the source) exceeds the ~500-line guideline; move-only prevents shrinking test text. Flag: consider a follow-up split.

### apps/core/tests.py (116 tests → 116)
| Target file | Kind | Classes | Count |
|-------------|------|---------|-------|
| `apps/core/test_settings_db.py` | db | TestAppSettingsModel, TestGstRateModel, TestGstRateValidators, TestAppSettingsDatabaseConstraint, TestAppSettingsDatabaseCheckConstraint, TestSpectacularSchema, TestNumberSeriesModel, TestPurgeIdempotencyKeysCommand, TestOpenApiParameter, TestIdempotencyModel | 5+6+5+1+1+3+3+3+1+2 = 30 |
| `apps/core/test_settings_api.py` | api | TestSettingsAPI, TestAppSettingsSerializerValidation, TestGstRatesAPI, TestNextNumberService, TestIdempotencyDecoratorBasic, TestIdempotencyDecoratorAudit, TestIdempotencyDecimalStorage, TestIdempotencyDifferentUsers, TestNoTestRoutesInProduction | 9+3+8+12+11+1+1+1+1 = 47 |
| `apps/core/test_next_number_concurrency.py` | concurrency | TestNextNumberOutsideTransaction, TestNextNumberConcurrency, TestNextNumberFinancialYearBoundary, TestNextNumberRollback, TestNextNumberConcurrencyNewFY, TestNextNumberCustomFYStartMonth, TestNextNumberPrefixValidation, TestNextNumberRetryLimit, TestFirstEverINVRule, TestRealLockNotAvailable | 2+1+2+1+1+2+4+1+3+1 = 18 |
| `apps/core/test_idempotency_concurrency.py` | concurrency | TestIdempotencyConcurrency, TestIdempotencyLockTimeout, TestIdempotencyErrorPropagation | 2+3+2 = 7 |
| `apps/core/test_core_unit.py` | unit | TestComputeRequestHash, TestAdvisoryLockKey | 8+6 = 14 |
Total = 30 + 47 + 18 + 7 + 14 = 116 ✓
- Flags: TestNextNumberService uses `self.client` in one test (assigned api, mostly next_number db logic — mixed, flagged). TestComputeRequestHash / TestAdvisoryLockKey are pure (unit) but `TestCase`-based — verify they pass without DB.
- Shared module-level helper `User = get_user_model()` used across api/concurrency target files → move byte-identical to `backend/testsupport/legacy_core.py`, import in each needing file. `_canonical_json` usage to be verified (single vs multiple files).

### apps/core/test_audit.py (46 tests → 46)
| Target file | Kind | Classes | Count |
|-------------|------|---------|-------|
| `apps/core/test_audit_db.py` | db | TestAuditLogModel, TestAuditService, TestSpectacularAuditLog | 5+14+1 = 20 |
| `apps/core/test_audit_concurrency.py` | concurrency | TestAuditLogQuerysetBlocking, TestAuditLogTrigger | 3+3 = 6 |
| `apps/core/test_audit_api.py` | api | TestAuditLogAPI, TestWiredActions | 13+7 = 20 |
Total = 20 + 6 + 20 = 46 ✓

### apps/stock/test_stock_service.py (79 tests → 79)
| Target file | Kind | Classes | Count |
|-------------|------|---------|-------|
| `apps/stock/test_stock_costing_unit.py` | unit | TestCosting, TestStockFieldWriteScan, TestNoNowInStockApp, TestNoGstOrHsnInStockApp | 2+18+3+1 = 24 |
| `apps/stock/test_stock_model_db.py` | db | TestStockMovementModel, TestStockServiceValidation, TestStockServiceOpensAndSales, TestStockServiceBatch, TestHasStockHistoryWithMovement, TestLostUpdateProtection, TestNoAuditEntriesByStockService | 9+17+8+5+3+1+1 = 44 |
| `apps/stock/test_stock_movement_concurrency.py` | concurrency | TestStockMovementAppendOnly, TestStockServiceEntryRequirement, TestStockServiceDeadlockSafe | 9+1+1 = 11 |
Total = 24 + 44 + 11 = 79 ✓
- Flags: TestHasStockHistoryWithMovement has one test hitting the API via `APIClient()` (creates its own client) — assigned db, mixed flag. TestCosting / TestStockFieldWriteScan / TestNoNowInStockApp / TestNoGstOrHsnInStockApp are pure (unit) but `TestCase`-based — verify they pass without DB.
- Shared module-level helpers `User`, `OPENING/SALE/.../ADJ_IN`, `TODAY`, `_company`, `_product`, `_settings`, `_movement` are shared across unit+db+concurrency target files → move byte-identical to `backend/testsupport/legacy_stock.py`, import in each needing file.

## 3. Files already following the standard (keep name, add single pytestmark only)
- `apps/catalog/test_catalog_api.py` → `pytestmark = pytest.mark.api`
- `apps/catalog/test_products_api.py` → `pytestmark = pytest.mark.api`
- `common/tests/test_api_conventions.py` → `pytestmark.api`
- `common/tests/test_errors.py` → `pytestmark.unit`
- `common/tests/test_exceptions.py` → `pytestmark.unit`
- `common/tests/test_money.py` → `pytestmark.unit`
- `common/tests/test_openapi.py` → `pytestmark.db`
- `common/tests/test_pagination.py` → `pytestmark.unit`
Already-marked single-kind (keep unchanged): `test_costing_concurrency.py`, `test_costing_db.py`, `test_costing_limits_db.py`, `test_costing_unit.py`, `test_stock_no_float_unit.py`.

## 4. Basename uniqueness (within same package)
All proposed target basenames are unique within their package:
- accounts: test_auth_api.py, test_accounts_db.py
- catalog: test_company_api.py, test_validators_unit.py, test_products_db.py (+ existing test_catalog_api.py, test_products_api.py)
- core: test_settings_db.py, test_settings_api.py, test_next_number_concurrency.py, test_idempotency_concurrency.py, test_core_unit.py (+ existing test_audit_*.py, test_urls.py)
- stock: test_stock_costing_unit.py, test_stock_model_db.py, test_stock_movement_concurrency.py (+ existing test_costing_*, test_stock_no_float_unit.py, test_stock_service.py removed)
- common: existing names unchanged.
No collisions.

## 5. Strings referring to legacy module paths
Grep for `apps.<app>.tests` / `common.tests` across backend found **none**. No `mock.patch` to legacy test modules, no imports from test modules. Nothing to keep valid.
Note: `apps/core/test_urls.py` is referenced via `override_settings` dotted strings elsewhere (task context); it is NOT touched — listed as follow-up.

## 6. Anything that cannot be assigned / flags requiring verification
- Pure-but-`TestCase` classes assigned to `unit`: `TestValidators`, `TestComputeRequestHash`, `TestAdvisoryLockKey`, `TestCosting`, `TestStockFieldWriteScan`, `TestNoNowInStockApp`, `TestNoGstOrHsnInStockApp`, plus common `test_errors`/`test_exceptions`/`test_pagination`. Verify each passes with no DB (pytest-django blocks DB for unit).
- Mixed classes assigned one kind + flagged: `TestNextNumberService` (api, one `self.client` test), `TestHasStockHistoryWithMovement` (db, one API-client test).
- Helper consolidation: `User = get_user_model()` → `testsupport/legacy_core.py`; stock helper block → `testsupport/legacy_stock.py`. `_canonical_json` usage TBD.
- `test_products_db.py` exceeds ~500-line guideline (move-only).
- `apps/core/test_urls.py` not touched (follow-up). `apps/catalog/test_gate2_acceptance.py` not present.
- STEP 2 will add imports from `testsupport/legacy_<app>.py` to target files that need shared helpers (beyond the legacy import block) — this is the intended `testsupport/legacy_<app>.py` mechanism; test bodies remain byte-identical.

STOP — awaiting "PLAN APPROVED" before STEP 2.

## Corrections (T-TEST-01a: make the reorganisation CI-clean and the checker honest)

- `backend/pytest.ini`: `testpaths` entry `backend/acceptance` → `acceptance` (pytest.ini lives inside `backend/`, so the entry was doubly-qualified). Proven: `backend/acceptance/` collects exactly 1 acceptance test with `python -m pytest -m acceptance -q` (1 passed, 661 deselected), then the temp proof file was deleted.
- `backend/tools/test_reorg_baseline.json`: file paths stored relative to `backend/` with forward slashes (no drive letters or user names); hashes, names, lineno, total and path-less ids unchanged (nothing recomputed). Added `expected_changes` section documenting `TestNoGstOrHsnInStockApp`: old hash `23585a20...` → new hash `763bec8c...`; reason: the self-scan excluded the deleted file name `test_stock_service.py`; now excludes `test_stock_costing_unit.py`.
- `backend/tools/test_reorg_check.py`: `verify` now tolerates the documented expected change exactly once — reported as `EXPECTED CHANGE (documented)` — and exits 0 only when every other check passes AND the class hash equals the recorded new hash (any further edit to that class fails). Added `# ruff: noqa: T201` (intentional `print`).
- `backend/tools/test_reorg_move.py`: added `# ruff: noqa: T201` (intentional `print`).
- Reorganized test files: `import pytest` and all imports moved above the module-level `pytestmark`, imports isort-sorted (fixes E402/I001). Test text is byte-identical — `verify` confirms every class/function/helper hash unchanged except the documented `TestNoGstOrHsnInStockApp`. `B007`/`F841`/`UP038` in the tool scripts resolved (unused `_end_lineno`, dropped dead `helper_counts` assignment, `isinstance` union).
- `ruff check .` exit 0 (all checks passed); `ruff format --check .` exit 0 (all 163 files already formatted, no CRLF issues).
- `python manage.py makemigrations --check --dry-run`: no changes detected. `python manage.py export_openapi`: `docs/openapi.json` unchanged (empty diff).

## Phase B — T-TEST-01b: honest kinds, files by feature, nothing over 600 lines

Goal: reorganise the 661 moved tests so every file is `test_<feature>_<kind>.py`,
exactly one kind per file, every file under 600 lines, and the concurrency count
equals the number of tests that start threads or hold locks across connections
(11). Move-only: no test body/name/class/base/decorator/assertion/parameter/
string-literal changes EXCEPT the documented file-name edit in
`TestNoGstOrHsnInStockApp` (Step 3). No test added/removed/merged/skipped; total
stays 661 with the same path-less node ids. `apps/core/test_urls.py` is NOT
touched. No acceptance test created. Change nothing below until "PLAN APPROVED".

### Step 0 evidence (gathered; read-only)

- `python backend/tools/test_reorg_check.py verify`: VERIFY OK, 661 tests, one documented expected change
  (`TestNoGstOrHsnInStockApp` 23585a20.. -> 763bec8c..).
- Name-dependent tests (hard-code their own file name as a string literal):
  - `TestNoGstOrHsnInStockApp` (apps/stock/test_stock_costing_unit.py:514):
    `if path.name == "test_stock_costing_unit.py":` -> must become
    `Path(__file__).name`. Moves to test_stock_rules_db.py in Phase B.
  - Already safe (use `Path(__file__)` dynamically + pattern exclusion, no own-file
    string literal): `TestStockFieldWriteScan`, `TestNoNowInStockApp`
    (test_stock_costing_unit.py), `TestErrorCodeLiterals` (common/tests/test_errors.py),
    `test_stock_no_float_unit.py` (STOCK_DIR/SELF).
- Threads/locks (mechanical scan for threading/Thread/ThreadPoolExecutor/Barrier/
  connection.close/select_for_update in class body): real concurrency =
  `TestIdempotencyConcurrency`(2), `TestIdempotencyLockTimeout`(3),
  `TestNextNumberConcurrency`(1), `TestNextNumberConcurrencyNewFY`(1),
  `TestRealLockNotAvailable`(1), `TestStockServiceDeadlockSafe`(1),
  `TestConcurrentPurchases`(1), `TestMixedPurchaseSaleThreads`(1) = **11 tests**.
  The other 33 concurrency-marked tests are TransactionTestCase without threads ->
  db.
- Unit with database stopped (`docker compose stop db`, then `pytest -m unit`,
  DB restarted after): **27 pass** (pure functions in test_costing_unit.py and
  test_stock_no_float_unit.py); **87 error** at `django_db_setup` (connection
  timeout) in 17 TestCase-based classes -> mislabeled unit, move to db:
  `TestValidators`, `TestComputeRequestHash`, `TestAdvisoryLockKey`,
  `TestErrorCodeLiterals`, `TestCustomExceptionHandler`, `TestDecimalInResponse`,
  `TestExtendedExceptionHandler`, `TestD`, `TestQ2`, `TestQ3`, `TestQ4`,
  `TestSafeSum`, `TestStandardPagination`, `TestCosting`, `TestStockFieldWriteScan`,
  `TestNoNowInStockApp`, `TestNoGstOrHsnInStockApp`.
- File sizes (lines): over 600 -> test_products_api.py 1276, test_products_db.py
  1010, test_settings_api.py 864, test_stock_model_db.py 736, test_catalog_api.py
  762. All others under 600. Split estimates below are confirmed at execution.

### Kind definitions (exact)
- unit: no database, passes with DB server stopped (plain functions). Enforced by
  conftest django_db_blocker (Step 4).
- db: needs the database, no HTTP client, no threads (TransactionTestCase without
  threads is db).
- api: calls URLs through a Django test client / APIClient / api_client / auth_client.
- concurrency: starts threads or deliberately holds database locks across two connections.
- acceptance: cross-app gate tests in backend/acceptance (none in this task).
- A file contains classes of ONE kind only. A class is never split.

### Target structure (current file -> target file; counts add to 661)

accounts (30):
- test_auth_api.py | api | auth | TestAuthEndpoints(24), TestAuthEndpointsProduction(1) | 25 | 423 | keep
- test_accounts_db.py | db | accounts_command | TestCreateOwnerCommand(3), TestLoginAttemptModel(2) | 5 | 67 | keep

catalog (276):
- test_companies_api.py | api | companies | TestCompanyCreate(9), TestCompanyList(7), TestCompanyDetail(7), TestCompanyDeactivateActivate(5), TestCompanyAudit(4), TestCompanyAuthentication(1) | 33 | 365 | keep (renamed from test_company_api.py)
- test_products_write_api.py | api | products_write | TestProductAuth(1), TestProductCreate(13), TestProductDetail(9), TestProductPackChange(4), TestProductService(4), TestProductDeactivateActivate(4) | 35 | ~490 | split from test_products_api.py
- test_products_list_api.py | api | products_list | TestProductList(18) | 18 | ~250 | split from test_products_api.py
- test_products_lookup_api.py | api | products_lookup | TestProductLookup(9), TestProductSuggest(6) | 15 | ~210 | split from test_products_api.py
- test_products_search_api.py | api | products_search | TestProductSearchWildcards(13) | 13 | ~180 | split from test_products_api.py
- test_products_trigram_index_api.py | api | products_trigram_index | TestProductTrigramIndexes(9) | 9 | ~130 | split from test_products_api.py
- test_catalog_readiness_api.py | api | catalog_readiness | TestCatalogAuthentication(1), TestCatalogMethodNotAllowed(1), TestCompaniesList(16), TestReadinessList(18), TestReadinessEquivalence(2), TestReadinessSummary(2), TestCatalogQueryCounts(3), TestCatalogRoutes(3), TestCompanyRoutesReverseResolve(1) | 47 | ~430 | split from test_catalog_api.py
- test_products_model_db.py | db | products_model | TestProductRequiredFields(2), TestProductCode(9), TestProductLabels(6), TestProductHsn(5), TestProductMinStock(2), TestProductStockFieldsReadOnly(2), TestProductCustomFields(4), TestProductDisplayName(4), TestProductPrecision(3) | 37 | ~480 | split from test_products_db.py
- test_products_constraints_db.py | db | products_constraints | TestProductPackSizeAndUnit(6), TestProductPricesAndGst(8), TestProductDbConstraints(21) | 35 | ~480 | split from test_products_db.py
- test_products_db.py | db | products | TestProductBillingReady(5), TestProductDuplicateVariants(5), TestProductDeactivate(4), TestCompanyService(11), TestProductActivateDeactivateNoAudit(2) | 27 | ~300 | keep (subset of test_products_db.py)
- test_validators_db.py | db | validators | TestValidators(7) | 7 | ~90 | split from test_validators_unit.py (TestCase->db)

core (162 = api 67 + db 87 + concurrency 8):
- test_settings_api.py | api | settings | TestSettingsAPI(9), TestAppSettingsSerializerValidation(3), TestNoTestRoutesInProduction(1) | 13 | ~200 | split from test_settings_api.py
- test_gst_rates_api.py | api | gst_rates | TestGstRatesAPI(8) | 8 | ~140 | split from test_settings_api.py
- test_idempotency_api.py | api | idempotency | TestIdempotencyDecoratorBasic(11), TestIdempotencyDecoratorAudit(1), TestIdempotencyDecimalStorage(1), TestIdempotencyDifferentUsers(1) | 14 | ~240 | split from test_settings_api.py
- test_next_number_api.py | api | number_series | TestNextNumberService(12) | 12 | ~180 | split from test_settings_api.py
- test_audit_api.py | api | audit | TestAuditLogAPI(13), TestWiredActions(7) | 20 | 292 | keep
- test_settings_db.py | db | settings | TestAppSettingsModel(5), TestAppSettingsDatabaseConstraint(1), TestAppSettingsDatabaseCheckConstraint(1) | 7 | ~120 | split from test_settings_db.py
- test_gst_rates_db.py | db | gst_rates | TestGstRateModel(6), TestGstRateValidators(5) | 11 | ~180 | split from test_settings_db.py
- test_number_series_db.py | db | number_series | TestNumberSeriesModel(3), TestNextNumberOutsideTransaction(2), TestNextNumberFinancialYearBoundary(2), TestNextNumberRollback(1), TestNextNumberCustomFYStartMonth(2), TestNextNumberPrefixValidation(4), TestFirstEverINVRule(3), TestNextNumberRetryLimit(1) | 18 | ~260 | split from test_settings_db.py + test_next_number_concurrency.py
- test_idempotency_db.py | db | idempotency | TestPurgeIdempotencyKeysCommand(3), TestIdempotencyModel(2), TestIdempotencyErrorPropagation(2), TestComputeRequestHash(8), TestAdvisoryLockKey(6) | 21 | ~320 | split from test_settings_db.py + test_idempotency_concurrency.py + test_core_unit.py
- test_openapi_schema_db.py | db | openapi_schema | TestOpenApiParameter(1), TestSpectacularSchema(3) | 4 | ~90 | split from test_settings_db.py
- test_audit_db.py | db | audit | TestAuditLogModel(5), TestAuditService(14), TestSpectacularAuditLog(1), TestAuditLogQuerysetBlocking(3), TestAuditLogTrigger(3) | 26 | ~510 | test_audit_db.py + test_audit_concurrency.py
- test_idempotency_concurrency.py | concurrency | idempotency | TestIdempotencyConcurrency(2), TestIdempotencyLockTimeout(3) | 5 | ~360 | keep (subset)
- test_next_number_concurrency.py | concurrency | number_series | TestNextNumberConcurrency(1), TestNextNumberConcurrencyNewFY(1), TestRealLockNotAvailable(1) | 3 | ~150 | split from test_next_number_concurrency.py

stock (136 = unit 27 + db 106 + concurrency 3):
- test_costing_unit.py | unit | stock_costing | 26 pure functions | 26 | 208 | keep
- test_stock_no_float_unit.py | unit | stock_rules | test_no_float_used_for_money_values(1) | 1 | 64 | keep
- test_costing_db.py | db | stock_costing | 22 existing functions + TestCosting(2) | 24 | ~460 | keep + TestCosting
- test_costing_limits_db.py | db | stock_costing | 6 functions | 6 | 155 | keep
- test_stock_ledger_db.py | db | stock_ledger | TestStockMovementModel(9), TestStockMovementAppendOnly(9), TestHasStockHistoryWithMovement(3) | 21 | ~300 | split from test_stock_model_db.py + test_stock_movement_concurrency.py
- test_stock_service_db.py | db | stock_service | TestStockServiceValidation(17), TestStockServiceOpensAndSales(8), TestStockServiceBatch(5), TestNoAuditEntriesByStockService(1), TestLostUpdateProtection(1), TestStockServiceEntryRequirement(1) | 33 | ~440 | split from test_stock_model_db.py + test_stock_movement_concurrency.py
- test_stock_rules_db.py | db | stock_rules | TestStockFieldWriteScan(18), TestNoNowInStockApp(3), TestNoGstOrHsnInStockApp(1) | 22 | ~380 | split from test_stock_costing_unit.py (+ Path(__file__).name edit)
- test_stock_service_concurrency.py | concurrency | stock_service | TestStockServiceDeadlockSafe(1) | 1 | ~60 | split from test_stock_movement_concurrency.py
- test_costing_concurrency.py | concurrency | stock_costing | TestConcurrentPurchases(1), TestMixedPurchaseSaleThreads(1) | 2 | 131 | keep

common (57):
- test_api_conventions.py | api | api_conventions | TestApiConventions(8), TestPaginationDefaults(1) | 9 | 115 | keep
- test_errors_db.py | db | errors | TestErrorCodeLiterals(1) | 1 | ~40 | split from test_errors.py
- test_exceptions_db.py | db | exceptions | TestCustomExceptionHandler(4), TestDecimalInResponse(1), TestExtendedExceptionHandler(8) | 13 | ~140 | split from test_exceptions.py
- test_money_db.py | db | money | TestD(5), TestQ2(6), TestQ4(2), TestQ3(4), TestSafeSum(4) | 21 | ~80 | split from test_money.py
- test_pagination_db.py | db | pagination | TestStandardPagination(7) | 7 | ~50 | split from test_pagination.py
- test_openapi_db.py | db | openapi_schema | TestHandler500(2), TestExportOpenApi(1), TestRouteCoverage(3) | 6 | ~70 | split from test_openapi.py

### Counts
accounts 30 + catalog 276 + core 162 + stock 136 + common 57 = **661**.
Concurrency = 5 + 3 + 1 + 2 = **11**. Unit = 26 + 1 = **27** (plain functions only).
No two files in one package share a basename. No class is split.

### Classes that could not be assigned
None — every class is assigned above.

### Name-dependent classes (Step 3)
`TestNoGstOrHsnInStockApp` only. Edit: replace the hard-coded
`"test_stock_costing_unit.py"` with `Path(__file__).name`. Record in
`backend/tools/test_reorg_baseline.json` `expected_changes`:
old = current on-disk hash `763bec8c8b8c0100af118ee3f5b1db371919f7b0a1362c313136437250e3788e`,
new = hash after the edit (computed at execution), reason = "self-scan excluded the
deleted file name test_stock_costing_unit.py; now uses Path(__file__).name so it
survives renames". Verify exit 0 only when the recorded new hash matches.

### Files emptied/deleted after verify reports zero missing
All classes relocated; no test text lost. To be deleted only after verify green:
test_core_unit.py, test_validators_unit.py, test_stock_costing_unit.py,
test_stock_model_db.py, test_stock_movement_concurrency.py, test_catalog_api.py,
test_company_api.py, test_products_api.py, test_errors.py, test_exceptions.py,
test_money.py, test_pagination.py, test_openapi.py, test_audit_concurrency.py.

STOP — awaiting "PLAN APPROVED" before executing Step 2.

### Corrections applied (PLAN APPROVED WITH CORRECTIONS)

1. `TestProductTrigramIndexes` (9) is **db**, not api → `test_products_trigram_index_db.py`.
2. `TestNextNumberService` (12) is **db** (dominant need: service calls) → moved into `test_number_series_db.py`; `test_next_number_api.py` dropped.
3. `TestProductService` (4) proven mechanically db (no `self.client`/`APIClient`/`api_client`/`auth_client` anywhere in the class; it calls `ProductService.create_product_with_audit` / `update_product_with_audit` directly with serializers and helpers `_gst_rate`, `_company`): → `test_products_db.py`.
4. `TestCompanyRoutesReverseResolve` (1) is **db** (reverse/resolve only) → new `test_catalog_routes_db.py` (NOT in the readiness file).
5. `TestNoTestRoutesInProduction` (1) → `test_idempotency_api.py`.

### Helpers used by more than one target file (byte-identical moves)

All listed helpers CAN be moved byte-identical — no helper blocks execution, so no second PLAN APPROVED is needed.

| Helper | Legacy file | New home | Target files that import it |
|--------|-------------|----------|------------------------------|
| `User = get_user_model()` | apps/core/tests.py | testsupport/legacy_core.py | accounts: test_auth_api.py, test_accounts_db.py; core: test_settings_api.py, test_settings_db.py, test_idempotency_concurrency.py, test_audit_api.py, test_audit_concurrency.py, test_audit_db.py |
| Stock block (`User`, `OPENING`, `SALE`, `ADJ_OUT`, `PURCHASE`, `SALE_RETURN`, `CANCEL_REVERSAL`, `PURCHASE_RETURN`, `ADJ_IN`, `TODAY`, `_company`, `_product`, `_settings`, `_movement`) | apps/stock/test_stock_service.py | testsupport/legacy_stock.py | test_stock_costing_unit.py, test_stock_ledger_db.py, test_stock_service_db.py, test_stock_rules_db.py, test_stock_service_concurrency.py, test_costing_db.py |
| `_ProductMixin` | apps/catalog/tests.py | testsupport/legacy_catalog.py | test_products_model_db.py, test_products_constraints_db.py, test_products_db.py |

Single-file helpers (stay in their one target file, NOT moved to testsupport):
- `_FakeRequest` → test_products_db.py only.
- `_auth_client`, `_company_payload`, `LIST_URL` → test_companies_api.py only.

### Corrected target structure (counts add to 661)

accounts (30): api 25, db 5
- test_auth_api.py | api | auth: TestAuthEndpoints(24), TestAuthEndpointsProduction(1) = 25 | keep
- test_accounts_db.py | db | accounts_command: TestCreateOwnerCommand(3), TestLoginAttemptModel(2) = 5 | keep

catalog (276): api 156, db 120
- test_companies_api.py | api | companies: 33 | keep (renamed from test_company_api.py)
- test_products_write_api.py | api | products_write: TestProductAuth(1), TestProductCreate(13), TestProductDetail(9), TestProductPackChange(4), TestProductDeactivateActivate(4) = 31 | split from test_products_api.py (TestProductService removed → db)
- test_products_list_api.py | api | products_list: TestProductList(18) = 18 | split from test_products_api.py
- test_products_lookup_api.py | api | products_lookup: TestProductLookup(9), TestProductSuggest(6) = 15 | split from test_products_api.py
- test_products_search_api.py | api | products_search: TestProductSearchWildcards(13) = 13 | split from test_products_api.py
- test_catalog_readiness_api.py | api | catalog_readiness: TestCatalogAuthentication(1), TestCatalogMethodNotAllowed(1), TestCompaniesList(16), TestReadinessList(18), TestReadinessEquivalence(2), TestReadinessSummary(2), TestCatalogQueryCounts(3), TestCatalogRoutes(3) = 46 | split from test_catalog_api.py (TestCompanyRoutesReverseResolve removed → db)
- test_catalog_routes_db.py | db | catalog_routes: TestCompanyRoutesReverseResolve(1) = 1 | NEW
- test_products_trigram_index_db.py | db | products_trigram_index: TestProductTrigramIndexes(9) = 9 | split from test_products_api.py (db now)
- test_products_model_db.py | db | products_model: TestProductRequiredFields(2), TestProductCode(9), TestProductLabels(6), TestProductHsn(5), TestProductMinStock(2), TestProductStockFieldsReadOnly(2), TestProductCustomFields(4), TestProductDisplayName(4), TestProductPrecision(3) = 37 | split from test_products_db.py
- test_products_constraints_db.py | db | products_constraints: TestProductPackSizeAndUnit(6), TestProductPricesAndGst(8), TestProductDbConstraints(21) = 35 | split from test_products_db.py
- test_products_db.py | db | products: TestProductBillingReady(5), TestProductDuplicateVariants(5), TestProductDeactivate(4), TestCompanyService(11), TestProductActivateDeactivateNoAudit(2), TestProductService(4) = 31 | keep (subset of test_products_db.py)
- test_validators_db.py | db | validators: TestValidators(7) = 7 | split from test_validators_unit.py (TestCase→db)

core (162): api 55, db 99, concurrency 8
- test_settings_api.py | api | settings: TestSettingsAPI(9), TestAppSettingsSerializerValidation(3) = 12 | split from test_settings_api.py
- test_gst_rates_api.py | api | gst_rates: TestGstRatesAPI(8) = 8 | split from test_settings_api.py
- test_idempotency_api.py | api | idempotency: TestIdempotencyDecoratorBasic(11), TestIdempotencyDecoratorAudit(1), TestIdempotencyDecimalStorage(1), TestIdempotencyDifferentUsers(1), TestNoTestRoutesInProduction(1) = 15 | split from test_settings_api.py
- test_audit_api.py | api | audit: TestAuditLogAPI(13), TestWiredActions(7) = 20 | keep
- test_settings_db.py | db | settings: TestAppSettingsModel(5), TestAppSettingsDatabaseConstraint(1), TestAppSettingsDatabaseCheckConstraint(1) = 7 | split from test_settings_db.py
- test_gst_rates_db.py | db | gst_rates: TestGstRateModel(6), TestGstRateValidators(5) = 11 | split from test_settings_db.py
- test_number_series_db.py | db | number_series: TestNumberSeriesModel(3), TestNextNumberOutsideTransaction(2), TestNextNumberFinancialYearBoundary(2), TestNextNumberRollback(1), TestNextNumberCustomFYStartMonth(2), TestNextNumberPrefixValidation(4), TestFirstEverINVRule(3), TestNextNumberRetryLimit(1), TestNextNumberService(12) = 30 | split from test_settings_db.py + test_next_number_concurrency.py
- test_idempotency_db.py | db | idempotency: TestPurgeIdempotencyKeysCommand(3), TestIdempotencyModel(2), TestIdempotencyErrorPropagation(2), TestComputeRequestHash(8), TestAdvisoryLockKey(6) = 21 | split from test_settings_db.py + test_idempotency_concurrency.py + test_core_unit.py
- test_openapi_schema_db.py | db | openapi_schema: TestOpenApiParameter(1), TestSpectacularSchema(3) = 4 | split from test_settings_db.py
- test_audit_db.py | db | audit: TestAuditLogModel(5), TestAuditService(14), TestSpectacularAuditLog(1), TestAuditLogQuerysetBlocking(3), TestAuditLogTrigger(3) = 26 | test_audit_db.py + test_audit_concurrency.py
- test_idempotency_concurrency.py | concurrency | idempotency: TestIdempotencyConcurrency(2), TestIdempotencyLockTimeout(3) = 5 | keep (subset)
- test_next_number_concurrency.py | concurrency | number_series: TestNextNumberConcurrency(1), TestNextNumberConcurrencyNewFY(1), TestRealLockNotAvailable(1) = 3 | split from test_next_number_concurrency.py

stock (136): unit 27, db 106, concurrency 3
- test_costing_unit.py | unit | stock_costing: 26 pure functions = 26 | keep
- test_stock_no_float_unit.py | unit | stock_rules: test_no_float_used_for_money_values(1) = 1 | keep
- test_costing_db.py | db | stock_costing: 22 existing functions + TestCosting(2) = 24 | keep + TestCosting
- test_costing_limits_db.py | db | stock_costing: 6 functions = 6 | keep
- test_stock_ledger_db.py | db | stock_ledger: TestStockMovementModel(9), TestStockMovementAppendOnly(9), TestHasStockHistoryWithMovement(3) = 21 | split from test_stock_model_db.py + test_stock_movement_concurrency.py
- test_stock_service_db.py | db | stock_service: TestStockServiceValidation(17), TestStockServiceOpensAndSales(8), TestStockServiceBatch(5), TestNoAuditEntriesByStockService(1), TestLostUpdateProtection(1), TestStockServiceEntryRequirement(1) = 33 | split from test_stock_model_db.py + test_stock_movement_concurrency.py
- test_stock_rules_db.py | db | stock_rules: TestStockFieldWriteScan(18), TestNoNowInStockApp(3), TestNoGstOrHsnInStockApp(1) = 22 | split from test_stock_costing_unit.py (+ Path(__file__).name edit)
- test_stock_service_concurrency.py | concurrency | stock_service: TestStockServiceDeadlockSafe(1) = 1 | split from test_stock_movement_concurrency.py
- test_costing_concurrency.py | concurrency | stock_costing: TestConcurrentPurchases(1), TestMixedPurchaseSaleThreads(1) = 2 | keep

common (57): api 9, db 48
- test_api_conventions.py | api | api_conventions: TestApiConventions(8), TestPaginationDefaults(1) = 9 | keep
- test_errors_db.py | db | errors: TestErrorCodeLiterals(1) = 1 | split from test_errors.py
- test_exceptions_db.py | db | exceptions: TestCustomExceptionHandler(4), TestDecimalInResponse(1), TestExtendedExceptionHandler(8) = 13 | split from test_exceptions.py
- test_money_db.py | db | money: TestD(5), TestQ2(6), TestQ4(2), TestQ3(4), TestSafeSum(4) = 21 | split from test_money.py
- test_pagination_db.py | db | pagination: TestStandardPagination(7) = 7 | split from test_pagination.py
- test_openapi_db.py | db | openapi_schema: TestHandler500(2), TestExportOpenApi(1), TestRouteCoverage(3) = 6 | split from test_openapi.py

### Final marker counts
unit 27 + concurrency 11 + acceptance 0 + api 245 + db 378 = **661**.
TestProductService proven db (no HTTP client) → api stays 245, db stays 378 (matches the expected case; no api→db shift needed).

### Line-count rule (measured after split)
Every file under 600 lines measured with `wc -l` after the split. If any file would exceed 600, split by class groups (a class is never split) and note it here. Estimates above: all target files under 600; confirmed at execution.

No class is split. No two files in one package share a basename. No acceptance test created. `apps/core/test_urls.py` not touched.

Proceeding to Step 2 execution.
