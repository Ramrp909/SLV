# Task Report: T-401 Purchase GST calculation (pure)

- Status: review
- Agent Manager session ID: —
- Files created:
  - backend/apps/purchasing/__init__.py
  - backend/apps/purchasing/calc.py
  - backend/apps/purchasing/test_purchasing_calc_unit.py
  - docs/workflow/reports/T-401-report.md
- Files changed:
  - docs/workflow/phase-4-purchasing-status.md (T-401 status -> review)
- Commands run (from backend/, with DJANGO_SECRET_KEY set):
  - `python -m pytest apps/purchasing -q -k calc` → 23 passed
  - `python -m pytest -m unit -q` → 112 passed, 795 deselected
  - `python -m ruff check apps/purchasing` → All checks passed
  - `python -m ruff format --check apps/purchasing` → 8 files already formatted
  - `python -m ruff check .` → All checks passed
  - `python -m ruff format --check .` → 200 files already formatted
  - `python manage.py makemigrations --check --dry-run` → No changes detected
- Test results: purchasing calc 23/23 pass; full unit suite 112/112 pass
- DB-dependent checks (NOT run — no PostgreSQL in this environment):
  - `common/tests/test_errors_db.py` → ERROR (connection timeout; TestErrorCodeLiterals is `db`-marked)
  - full `python -m pytest` → blocked (requires PostgreSQL test DB)
  - `check_all.ps1` → timed out at DB-dependent steps (full suite, concurrency, spectacular); ruff/makemigrations portions pass
  These are environment limitations, not code failures; the error-code scan logic is satisfied because calc.py now imports GST_RATE_NOT_APPROVED/VALIDATION_ERROR from common.errors and defines no local error-code string literals.
- Blueprint conflicts: none
- Corrections applied vs desktop review FAIL:
  1. GST_RATE_NOT_APPROVED imported from common.errors (no local string literal).
  2. INVALID_PURCHASE_LINE removed; input-validation uses centralized VALIDATION_ERROR (no documented rule justifies a new centralized code).
  3. inventory_cost_per_unit quantised to q4 (4 decimals), matching Product.avg_buying_price / StockMovement.unit_cost (decimal_places=4), StockService unit_cost validation, and costing.q4. Documented in calc.py docstring. Done criterion (300/400 recoverable, 354/472 non-recoverable per-unit costs) still reproduced numerically.
  4. NaN / Infinity inputs rejected with PurchaseCalcError (VALIDATION_ERROR).
  5. Added tests: negative/zero quantity, negative unit price, zero unit price, zero GST rate, non-finite (NaN/±Infinity), approved-rate Decimal scale equivalence (18 vs 18.00), rounding boundary (half-up), fractional quantities (3 decimals qty, 4-decimal unit cost), complete purchase_totals CGST/SGST/IGST assertions, empty totals.
  6. Zero-valued money outputs use Decimal("0.00") (ZERO_MONEY constant).
  7. Removed unused Q2 test constant.
- Ready for review: yes (do NOT approve or commit; await desktop review)
