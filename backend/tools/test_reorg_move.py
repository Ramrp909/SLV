# ruff: noqa: T201
"""Throwaway move script for T-TEST-01 (move-only reorganisation).

Reads each legacy test file, cuts exact byte-identical line ranges using ast
(from the first decorator line, or the def/class line, to end_lineno, plus the
comment lines immediately above), and writes new flat test_<feature>_<kind>.py
files. Test text is never regenerated or retyped -- it is copied verbatim from
the source lines.

Each new file = legacy file's full import block + "import pytest" +
"pytestmark = pytest.mark.<kind>" + the moved test text blocks.

Shared module-level helpers used across multiple target files are written
byte-identical to backend/testsupport/legacy_<app>.py and imported by the
target files that need them. Nothing is deleted here; deletion of legacy files
happens only after `test_reorg_check.py verify` reports zero missing tests.
"""

from __future__ import annotations

import ast
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
APPS = BACKEND / "apps"
SUPPORT = BACKEND / "testsupport"

# (source_file, [(target_rel, kind, [class_names], [helper_class_names], [extra_import_lines])])
# helper_class_names: non-test classes (e.g. _ProductMixin) to carry along.
PLAN = [
    (
        "apps/accounts/tests.py",
        [
            (
                "apps/accounts/test_auth_api.py",
                "api",
                ["TestAuthEndpoints", "TestAuthEndpointsProduction"],
                [],
                [],
            ),
            (
                "apps/accounts/test_accounts_db.py",
                "db",
                ["TestCreateOwnerCommand", "TestLoginAttemptModel"],
                [],
                [],
            ),
        ],
    ),
    (
        "apps/catalog/tests.py",
        [
            (
                "apps/catalog/test_company_api.py",
                "api",
                [
                    "TestCompanyCreate",
                    "TestCompanyList",
                    "TestCompanyDetail",
                    "TestCompanyDeactivateActivate",
                    "TestCompanyAudit",
                    "TestCompanyAuthentication",
                ],
                [],
                [],
            ),
            ("apps/catalog/test_validators_unit.py", "unit", ["TestValidators"], [], []),
            (
                "apps/catalog/test_products_db.py",
                "db",
                [
                    "TestProductRequiredFields",
                    "TestProductCode",
                    "TestProductLabels",
                    "TestProductPackSizeAndUnit",
                    "TestProductPricesAndGst",
                    "TestProductBillingReady",
                    "TestProductHsn",
                    "TestProductMinStock",
                    "TestProductStockFieldsReadOnly",
                    "TestProductCustomFields",
                    "TestProductDisplayName",
                    "TestProductDuplicateVariants",
                    "TestProductDeactivate",
                    "TestProductDbConstraints",
                    "TestProductPrecision",
                    "TestCompanyService",
                    "TestProductActivateDeactivateNoAudit",
                ],
                ["_ProductMixin", "_FakeRequest"],
                [],
            ),
        ],
    ),
    (
        "apps/core/tests.py",
        [
            (
                "apps/core/test_settings_db.py",
                "db",
                [
                    "TestAppSettingsModel",
                    "TestGstRateModel",
                    "TestGstRateValidators",
                    "TestAppSettingsDatabaseConstraint",
                    "TestAppSettingsDatabaseCheckConstraint",
                    "TestSpectacularSchema",
                    "TestNumberSeriesModel",
                    "TestPurgeIdempotencyKeysCommand",
                    "TestOpenApiParameter",
                    "TestIdempotencyModel",
                ],
                [],
                ["from testsupport.legacy_core import User"],
            ),
            (
                "apps/core/test_settings_api.py",
                "api",
                [
                    "TestSettingsAPI",
                    "TestAppSettingsSerializerValidation",
                    "TestGstRatesAPI",
                    "TestNextNumberService",
                    "TestIdempotencyDecoratorBasic",
                    "TestIdempotencyDecoratorAudit",
                    "TestIdempotencyDecimalStorage",
                    "TestIdempotencyDifferentUsers",
                    "TestNoTestRoutesInProduction",
                ],
                [],
                ["from testsupport.legacy_core import User"],
            ),
            (
                "apps/core/test_next_number_concurrency.py",
                "concurrency",
                [
                    "TestNextNumberOutsideTransaction",
                    "TestNextNumberConcurrency",
                    "TestNextNumberFinancialYearBoundary",
                    "TestNextNumberRollback",
                    "TestNextNumberConcurrencyNewFY",
                    "TestNextNumberCustomFYStartMonth",
                    "TestNextNumberPrefixValidation",
                    "TestNextNumberRetryLimit",
                    "TestFirstEverINVRule",
                    "TestRealLockNotAvailable",
                ],
                [],
                ["from testsupport.legacy_core import User"],
            ),
            (
                "apps/core/test_idempotency_concurrency.py",
                "concurrency",
                [
                    "TestIdempotencyConcurrency",
                    "TestIdempotencyLockTimeout",
                    "TestIdempotencyErrorPropagation",
                ],
                [],
                ["from testsupport.legacy_core import User"],
            ),
            (
                "apps/core/test_core_unit.py",
                "unit",
                ["TestComputeRequestHash", "TestAdvisoryLockKey"],
                ["_canonical_json"],
                ["from testsupport.legacy_core import User"],
            ),
        ],
    ),
    (
        "apps/core/test_audit.py",
        [
            (
                "apps/core/test_audit_db.py",
                "db",
                ["TestAuditLogModel", "TestAuditService", "TestSpectacularAuditLog"],
                [],
                [],
            ),
            (
                "apps/core/test_audit_concurrency.py",
                "concurrency",
                ["TestAuditLogQuerysetBlocking", "TestAuditLogTrigger"],
                [],
                [],
            ),
            ("apps/core/test_audit_api.py", "api", ["TestAuditLogAPI", "TestWiredActions"], [], []),
        ],
    ),
    (
        "apps/stock/test_stock_service.py",
        [
            (
                "apps/stock/test_stock_costing_unit.py",
                "unit",
                [
                    "TestCosting",
                    "TestStockFieldWriteScan",
                    "TestNoNowInStockApp",
                    "TestNoGstOrHsnInStockApp",
                ],
                [],
                [
                    "from testsupport.legacy_stock import (",
                    "    User, TODAY,",
                    "    OPENING, SALE, ADJ_OUT, PURCHASE, SALE_RETURN,",
                    "    CANCEL_REVERSAL, PURCHASE_RETURN, ADJ_IN,",
                    "    _company, _product, _settings, _movement",
                    ")",
                ],
            ),
            (
                "apps/stock/test_stock_model_db.py",
                "db",
                [
                    "TestStockMovementModel",
                    "TestStockServiceValidation",
                    "TestStockServiceOpensAndSales",
                    "TestStockServiceBatch",
                    "TestHasStockHistoryWithMovement",
                    "TestLostUpdateProtection",
                    "TestNoAuditEntriesByStockService",
                ],
                [],
                [
                    "from testsupport.legacy_stock import (",
                    "    User, TODAY,",
                    "    OPENING, SALE, ADJ_OUT, PURCHASE, SALE_RETURN,",
                    "    CANCEL_REVERSAL, PURCHASE_RETURN, ADJ_IN,",
                    "    _company, _product, _settings, _movement",
                    ")",
                ],
            ),
            (
                "apps/stock/test_stock_movement_concurrency.py",
                "concurrency",
                [
                    "TestStockMovementAppendOnly",
                    "TestStockServiceEntryRequirement",
                    "TestStockServiceDeadlockSafe",
                ],
                [],
                [
                    "from testsupport.legacy_stock import (",
                    "    User, TODAY,",
                    "    OPENING, SALE, ADJ_OUT, PURCHASE, SALE_RETURN,",
                    "    CANCEL_REVERSAL, PURCHASE_RETURN, ADJ_IN,",
                    "    _company, _product, _settings, _movement",
                    ")",
                ],
            ),
        ],
    ),
]


def base_name(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return base_name(node.value) + "." + node.attr
    return "?"


def extract_import_block(lines, tree):
    ranges = [
        (n.lineno, n.end_lineno) for n in tree.body if isinstance(n, ast.Import | ast.ImportFrom)
    ]
    if not ranges:
        return ""
    first = min(r[0] for r in ranges)
    last = max(r[1] for r in ranges)
    return "".join(lines[first - 1 : last])


def extract_node_block(lines, node):
    start = node.lineno
    if node.decorator_list:
        start = node.decorator_list[0].lineno
    top = start
    i = start - 2
    while i >= 0:
        stripped = lines[i].strip()
        if stripped.startswith("#"):
            top = i + 1
            i -= 1
        elif stripped == "":
            break
        else:
            break
    return "".join(lines[top - 1 : node.end_lineno])


def collect_nodes(tree):
    classes = {}
    funcs = {}
    helpers = {}  # name -> node (module-level non-test defs/assigns)
    for n in tree.body:
        if isinstance(n, ast.ClassDef):
            classes[n.name] = n
        elif isinstance(n, ast.FunctionDef):
            if n.name.startswith("test_"):
                funcs[n.name] = n
            else:
                helpers[n.name] = n
        elif isinstance(n, ast.Assign):
            for t in n.targets:
                if isinstance(t, ast.Name):
                    helpers[t.id] = n
        elif isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name):
            helpers[n.target.id] = n
    return classes, funcs, helpers


def write_file(target_rel, parts):
    path = BACKEND / target_rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(parts), encoding="utf-8")
    print(f"WROTE {path}")


def build_new_file(import_block, kind, blocks, extra_imports=None):
    out = []
    out.append(import_block.rstrip("\n"))
    out.append("\n\nimport pytest\n\n")
    out.append(f"pytestmark = pytest.mark.{kind}\n\n")
    if extra_imports:
        for line in extra_imports:
            out.append(line + "\n")
        out.append("\n")
    for b in blocks:
        out.append(b.rstrip("\n") + "\n\n")
    return "".join(out)


def main():
    # --- 1. Build new test files per plan ---
    for source, entries in PLAN:
        src_path = BACKEND / source
        lines = src_path.read_text(encoding="utf-8").splitlines(keepends=True)
        tree = ast.parse(src_path.read_text(encoding="utf-8"), filename=str(src_path))
        import_block = extract_import_block(lines, tree)
        classes, funcs, helpers = collect_nodes(tree)

        for target_rel, kind, class_names, helper_class_names, extra_imports in entries:
            blocks = []
            # Extract in original source order so base/helper classes are
            # defined before the classes that use them (byte-identical order).
            ordered = []
            for nm in list(class_names) + list(helper_class_names):
                node = classes.get(nm) or funcs.get(nm) or helpers.get(nm)
                if node is None:
                    raise SystemExit(f"{source}: unknown class/func {nm}")
                ordered.append((node.lineno, node))
            ordered.sort(key=lambda t: t[0])
            blocks = [extract_node_block(lines, node) for _, node in ordered]
            content = build_new_file(import_block, kind, blocks, extra_imports)
            write_file(target_rel, content)

    # --- 2. testsupport/legacy_core.py : shared helper User ---
    SUPPORT.mkdir(parents=True, exist_ok=True)
    legacy_core = SUPPORT / "legacy_core.py"
    # move `User = get_user_model()` byte-identical from apps/core/tests.py
    core_lines = (APPS / "core" / "tests.py").read_text(encoding="utf-8").splitlines(keepends=True)
    core_tree = ast.parse(
        (APPS / "core" / "tests.py").read_text(encoding="utf-8"), filename="apps/core/tests.py"
    )
    _, _, core_helpers = collect_nodes(core_tree)
    user_node = core_helpers.get("User")
    if user_node is None:
        raise SystemExit("User helper not found in apps/core/tests.py")
    content = (
        '"""Test-support helpers shared by re-organised apps/core test files.\n'
        "Moved byte-identical from legacy apps/core/tests.py.\n"
        "testsupport must never be imported by production code (apps/, config/, common/).\n"
        '"""\n\n'
        "from django.contrib.auth import get_user_model\n\n"
        + "".join(core_lines[user_node.lineno - 1 : user_node.end_lineno])
        + "\n"
    )
    legacy_core.write_text(content, encoding="utf-8")
    print(f"WROTE {legacy_core}")

    # --- 3. testsupport/legacy_stock.py : shared helper block ---
    legacy_stock = SUPPORT / "legacy_stock.py"
    stock_lines = (
        (APPS / "stock" / "test_stock_service.py")
        .read_text(encoding="utf-8")
        .splitlines(keepends=True)
    )
    stock_tree = ast.parse(
        (APPS / "stock" / "test_stock_service.py").read_text(encoding="utf-8"),
        filename="apps/stock/test_stock_service.py",
    )
    _, _, stock_helpers = collect_nodes(stock_tree)
    helper_names = [
        "User",
        "OPENING",
        "SALE",
        "ADJ_OUT",
        "PURCHASE",
        "SALE_RETURN",
        "CANCEL_REVERSAL",
        "PURCHASE_RETURN",
        "ADJ_IN",
        "TODAY",
        "_company",
        "_product",
        "_settings",
        "_movement",
    ]
    missing = [n for n in helper_names if n not in stock_helpers]
    if missing:
        raise SystemExit(f"stock helpers missing: {missing}")
    # line ranges sorted; extract each
    blocks = []
    for n in helper_names:
        node = stock_helpers[n]
        blocks.append("".join(stock_lines[node.lineno - 1 : node.end_lineno]))
    content = (
        '"""Test-support helpers shared by re-organised apps/stock test files.\n'
        "Moved byte-identical from legacy apps/stock/test_stock_service.py.\n"
        "testsupport must never be imported by production code (apps/, config/, common/).\n"
        '"""\n\n'
        "from datetime import date\n"
        "from decimal import Decimal\n"
        "from django.contrib.auth import get_user_model\n"
        "from apps.catalog.models import Company, PackUnit, Product\n"
        "from apps.core.models import AppSettings\n"
        "from apps.stock.models import MovementType\n"
        "from apps.stock.services import MovementRequest\n\n"
        + "".join(b.rstrip("\n") + "\n\n" for b in blocks)
    )
    legacy_stock.write_text(content, encoding="utf-8")
    print(f"WROTE {legacy_stock}")


if __name__ == "__main__":
    main()
