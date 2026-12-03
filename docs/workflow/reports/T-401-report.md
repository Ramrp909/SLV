# Task Report: T-401 Purchase GST calculation (pure)

- Status: review
- Agent Manager session ID: —
- Files created:
  - backend/apps/purchasing/calc.py
  - backend/apps/purchasing/test_purchasing_calc_unit.py
  - docs/workflow/phase-4-purchasing-status.md
  - docs/workflow/reports/T-401-report.md
- Files changed:
  - backend/apps/purchasing/__init__.py (pre-existed as empty app marker in T-003; T-401 added the docstring only — not created here)
  - docs/workflow/phase-4-purchasing-status.md (T-401 status -> review)
- Commands run (from backend/, with DJANGO_SECRET_KEY set):
  - `python -m pytest apps/purchasing -q -k calc` → 25 passed
  - `python -m pytest -m unit -q` → 114 passed, 795 deselected
  - `python -m ruff check apps/purchasing` → All checks passed
  - `python -m ruff format --check apps/purchasing` → 8 files already formatted
  - `python -m ruff check .` → All checks passed
  - `python -m ruff format --check .` → 199 files already formatted
  - `python manage.py makemigrations --check --dry-run` → No changes detected
- Test results: purchasing calc 25/25 pass; full unit suite 114/114 pass
- DB-dependent checks:
  - `common/tests/test_errors_db.py` → PASSED 1/1 (ran against the configured PostgreSQL test database)
  - full `python -m pytest` (db/api/concurrency/acceptance) → NOT executed; not claimed as passed
  - `check_all.ps1` → NOT executed
  No full DB/concurrency/acceptance run was performed, so none of those are claimed as passed.
- Blueprint conflicts: none
- Corrections applied vs desktop review FAIL:
  1. GST_RATE_NOT_APPROVED imported from common.errors (no local string literal).
  2. INVALID_PURCHASE_LINE removed; input-validation uses centralized VALIDATION_ERROR (no documented rule justifies a new centralized code).
  3. inventory_cost_per_unit quantised to q4 (4 decimals), matching Product.avg_buying_price / StockMovement.unit_cost (decimal_places=4), StockService unit_cost validation, and costing.q4. Documented in calc.py docstring. Done criterion (300/400 recoverable, 354/472 non-recoverable per-unit costs) still reproduced numerically.
  4. NaN / Infinity inputs rejected with PurchaseCalcError (VALIDATION_ERROR).
  5. Added tests: negative/zero quantity, negative unit price, zero unit price, zero GST rate, non-finite (NaN/±Infinity), approved-rate Decimal scale equivalence (18 vs 18.00), rounding boundary (half-up), fractional quantities (3 decimals qty, 4-decimal unit cost), complete purchase_totals CGST/SGST/IGST assertions, empty totals.
  6. Zero-valued money outputs use Decimal("0.00") (ZERO_MONEY constant).
  7. Removed unused Q2 test constant.
- T-401 review corrections applied (this session):
  1. purchase_totals wraps every safe_sum in q2 so empty totals are Decimal("0.00") (exponent -2), not Decimal("0"); inventory_cost_per_unit stays ZERO_MONEY (Decimal("0.00")).
  2. test_purchase_totals_empty now asserts exact Decimal scale (exponent -2) for all zero totals including inventory_cost_per_unit.
  3. Added test_purchase_totals_igst_lines covering IGST lines with all tax totals asserted.
  4. Added test_fractional_quantity_q4_rounding_non_terminating_division exercising q4 rounding on a non-terminating per-unit division (100.01 / 3 -> 33.3367).
  5. Report distinguishes files created from files changed; __init__.py is listed as changed (pre-existed in T-003), not created.
- No hard-coded GST rates introduced; no unresolved accountant questions decided.
- Ready for review: yes (do NOT approve or commit; await desktop review)
