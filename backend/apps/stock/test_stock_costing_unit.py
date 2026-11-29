import ast
from dataclasses import MISSING
from decimal import Decimal
from pathlib import Path
from re import compile as re_compile

import pytest
from django.test import TestCase
from testsupport.legacy_stock import OPENING, _product

from apps.stock.costing import opening_average, outflow_unit_cost
from apps.stock.models import StockMovement

pytestmark = pytest.mark.unit


class TestCosting(TestCase):
    """Pure costing helpers (costing.py)."""

    def test_outflow_unit_cost_is_average_before(self):
        self.assertEqual(outflow_unit_cost(Decimal("350.0000")), Decimal("350.0000"))
        self.assertIsNone(outflow_unit_cost(None))

    def test_opening_average_quantises_to_4_dp(self):
        self.assertEqual(opening_average(Decimal("100.00005")), Decimal("100.0001"))
        self.assertEqual(opening_average(Decimal("100")), Decimal("100.0000"))


class TestStockFieldWriteScan(TestCase):
    """AST-based scan: stock fields are written ONLY by StockService.

    Parses every .py file under apps/ with the ast module (excluding tests,
    test files, migrations and apps/stock/services.py) and flags any of
    qty_on_hand, avg_buying_price, last_buying_price involved in:
      (a) assignment / augmented assignment / annotated assignment to an
          attribute with that name
      (b) keyword argument with that name in any call
      (c) setattr/getattr with a string constant of that name as an argument
      (d) string constants containing the name inside a list or tuple passed
          as update_fields or fields (bulk_update, save(update_fields=...))
      (e) string constant containing SQL UPDATE + product table + the name
      (f) F() / Value() expressions referencing a stock field inside an update

    Allowlist is keyed by (file, line text) with a reason, so a new write in
    an allowlisted file is still caught. Each allowlisted hit is printed.
    """

    STOCK_FIELDS = frozenset({"qty_on_hand", "avg_buying_price", "last_buying_price"})
    WRITE_KWARGS = frozenset({"update_fields", "fields"})

    # (file_path, stripped_line_text) -> reason
    ALLOWLIST = {
        (
            "apps/catalog/models.py",
            "qty_on_hand = models.DecimalField(max_digits=10, decimal_places=3, default=0, editable=False)",
        ): "stock field model definition (editable=False; stock engine only)",
        (
            "apps/catalog/models.py",
            "avg_buying_price = models.DecimalField(",
        ): "stock field model definition (editable=False; stock engine only)",
        (
            "apps/catalog/models.py",
            "last_buying_price = models.DecimalField(",
        ): "stock field model definition (editable=False; stock engine only)",
        (
            "apps/catalog/serializers.py",
            'STOCK_READ_ONLY_FIELDS = ("qty_on_hand", "avg_buying_price", "last_buying_price")',
        ): "read-only serializer declaration (STOCK_READ_ONLY_FIELDS tuple)",
        (
            "apps/catalog/serializers.py",
            '"qty_on_hand",',
        ): "read-only serializer declaration (fields / read_only_fields list)",
        (
            "apps/catalog/serializers.py",
            '"avg_buying_price",',
        ): "read-only serializer declaration (fields / read_only_fields list)",
        (
            "apps/catalog/serializers.py",
            '"last_buying_price",',
        ): "read-only serializer declaration (fields / read_only_fields list)",
        (
            "apps/catalog/services.py",
            "product.qty_on_hand != 0",
        ): "read-only read of stock field in has_stock_history()",
        (
            "apps/catalog/services.py",
            "product.avg_buying_price is not None",
        ): "read-only read of stock field in has_stock_history()",
        (
            "apps/catalog/services.py",
            "product.last_buying_price is not None",
        ): "read-only read of stock field in has_stock_history()",
        (
            "apps/catalog/views.py",
            '"qty_on_hand",',
        ): "read-only reference in PRODUCT_ORDERING_FIELDS list",
        (
            "apps/catalog/views.py",
            "qty_on_hand__gt=0",
        ): "read-only filter in stock_status queryset (not a write)",
        (
            "apps/catalog/views.py",
            "qty_on_hand__lte=0",
        ): "read-only filter in stock_status queryset (not a write)",
        (
            "apps/catalog/views.py",
            'qty_on_hand__lte=F("min_stock")',
        ): "read-only filter in stock_status queryset (not a write)",
    }

    @classmethod
    def _scan_source(cls, source: str, filename: str) -> list[tuple[int, str]]:
        """Return [(line_no, description)] of stock-field write violations in source."""
        stock_fields = cls.STOCK_FIELDS
        write_kwargs = cls.WRITE_KWARGS
        violations: list[tuple[int, str]] = []

        class Visitor(ast.NodeVisitor):
            def __init__(self) -> None:
                self.violations = violations

            def _add(self, node: ast.AST, desc: str) -> None:
                self.violations.append((node.lineno, desc))

            def _call_name(self, node: ast.AST) -> str:
                if isinstance(node, ast.Attribute):
                    return self._call_name(node.value) + "." + node.attr
                if isinstance(node, ast.Name):
                    return node.id
                return "?"

            def visit_Assign(self, node: ast.Assign) -> None:
                for target in node.targets:
                    if isinstance(target, ast.Attribute) and target.attr in stock_fields:
                        self._add(node, f"assignment to attribute {target.attr!r}")
                self.generic_visit(node)

            def visit_AugAssign(self, node: ast.AugAssign) -> None:
                if isinstance(node.target, ast.Attribute) and node.target.attr in stock_fields:
                    self._add(node, f"augmented assignment to attribute {node.target.attr!r}")
                self.generic_visit(node)

            def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
                if (
                    node.target is not None
                    and isinstance(node.target, ast.Attribute)
                    and node.target.attr in stock_fields
                ):
                    self._add(node, f"annotated assignment to attribute {node.target.attr!r}")
                self.generic_visit(node)

            def visit_Call(self, node: ast.Call) -> None:
                call_name = self._call_name(node.func)

                for kw in node.keywords:
                    if kw.arg in stock_fields:
                        self._add(node, f"keyword argument {kw.arg!r} in call to {call_name}")

                # setattr/getattr as built-in Name or as attribute
                is_setattr_getattr = False
                if isinstance(node.func, ast.Attribute) and node.func.attr in (
                    "setattr",
                    "getattr",
                ):
                    is_setattr_getattr = True
                    func_attr = node.func.attr
                elif isinstance(node.func, ast.Name) and node.func.id in ("setattr", "getattr"):
                    is_setattr_getattr = True
                    func_attr = node.func.id
                if is_setattr_getattr:
                    for arg in node.args:
                        if (
                            isinstance(arg, ast.Constant)
                            and isinstance(arg.value, str)
                            and arg.value in stock_fields
                        ):
                            self._add(
                                node,
                                f"{func_attr}() with string constant {arg.value!r}",
                            )

                for kw in node.keywords:
                    if kw.arg in write_kwargs and isinstance(kw.value, ast.List | ast.Tuple):
                        for elt in kw.value.elts:
                            if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                                for sf in stock_fields:
                                    if sf in elt.value:
                                        self._add(
                                            node,
                                            f"string constant {elt.value!r} containing stock field in {kw.arg}={call_name}",
                                        )

                if isinstance(node.func, ast.Attribute) and node.func.attr == "bulk_update":
                    if len(node.args) >= 2 and isinstance(node.args[1], ast.List | ast.Tuple):
                        for elt in node.args[1].elts:
                            if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                                for sf in stock_fields:
                                    if sf in elt.value:
                                        self._add(
                                            node,
                                            f"string constant {elt.value!r} containing stock field in bulk_update fields",
                                        )

                if isinstance(node.func, ast.Attribute) and node.func.attr == "update":
                    for arg in list(node.args) + [kw.value for kw in node.keywords]:
                        self._check_f_value_refs(arg)

                self.generic_visit(node)

            def _check_f_value_refs(self, node: ast.AST) -> None:
                if isinstance(node, ast.Call):
                    func_name = self._call_name(node.func)
                    if func_name in ("F", "Value"):
                        for arg in node.args:
                            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                                for sf in stock_fields:
                                    if sf == arg.value:
                                        self._add(
                                            node,
                                            f"{func_name}({arg.value!r}) references stock field inside update",
                                        )
                    for child in ast.iter_child_nodes(node):
                        self._check_f_value_refs(child)
                elif isinstance(node, ast.List | ast.Tuple | ast.Set | ast.Dict):
                    for child in ast.iter_child_nodes(node):
                        self._check_f_value_refs(child)
                elif isinstance(node, ast.BinOp):
                    self._check_f_value_refs(node.left)
                    self._check_f_value_refs(node.right)
                elif isinstance(node, ast.UnaryOp):
                    self._check_f_value_refs(node.operand)

        tree = ast.parse(source, filename=filename)
        Visitor().visit(tree)

        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                text = node.value
                # Rule (e): only flag string constants that look like real SQL
                # UPDATE statements (not docstrings or comments mentioning update).
                if re_compile(r"\bUPDATE\s+\w+\s+SET\b").search(text) and "product" in text.lower():
                    for sf in stock_fields:
                        if sf in text:
                            violations.append(
                                (
                                    node.lineno,
                                    f"SQL UPDATE string with product table and stock field {sf!r}",
                                )
                            )

        return violations

    @classmethod
    def _iter_app_files(cls, backend_dir: Path):
        for path in sorted(backend_dir.rglob("apps/**/*.py")):
            rel = path.relative_to(backend_dir)
            parts = rel.parts
            if parts[0] != "apps":
                continue
            if "tests" in parts:
                continue
            name = parts[-1]
            if name == "tests.py" or name.startswith("test_") or name.endswith("_tests.py"):
                continue
            if "migrations" in parts:
                continue
            key = rel.as_posix()
            if key == "apps/stock/services.py":
                continue
            yield path, key

    def test_no_stock_field_assignments_outside_stock_service(self):
        backend_dir = Path(__file__).resolve().parent.parent.parent  # backend/
        violations = []
        allowlisted_hits = []
        for path, key in self._iter_app_files(backend_dir):
            text = path.read_text(encoding="utf-8")
            file_violations = self._scan_source(text, key)
            for line_no, desc in file_violations:
                line_text = text.splitlines()[line_no - 1].strip()
                hit = f"{key}:{line_no}: {line_text!r} ({desc})"
                allow_key = (key, line_text)
                if allow_key in self.ALLOWLIST:
                    allowlisted_hits.append((hit, self.ALLOWLIST[allow_key]))
                else:
                    violations.append(hit)
        print("\nAllowlisted stock-field hits:")  # noqa: T201 - required by task: report allowlisted hits
        for hit, reason in sorted(allowlisted_hits):
            print(f"  {hit}  # {reason}")  # noqa: T201 - required by task: report allowlisted hits
        self.assertFalse(
            violations,
            "Stock fields written outside StockService (only apps/stock/services.py may write them):\n"
            + "\n".join(sorted(violations)),
        )

    def test_scan_flags_attribute_assignment(self):
        source = "product.qty_on_hand = Decimal('5')\n"
        violations = self._scan_source(source, "<snippet>")
        self.assertEqual(len(violations), 1)
        self.assertIn("assignment to attribute", violations[0][1])

    def test_scan_flags_augmented_assignment(self):
        source = "product.qty_on_hand += Decimal('1')\n"
        violations = self._scan_source(source, "<snippet>")
        self.assertEqual(len(violations), 1)
        self.assertIn("augmented assignment", violations[0][1])

    def test_scan_flags_annotated_assignment(self):
        source = "product.qty_on_hand: Decimal = Decimal('5')\n"
        violations = self._scan_source(source, "<snippet>")
        self.assertEqual(len(violations), 1)
        self.assertIn("annotated assignment", violations[0][1])

    def test_scan_flags_keyword_arg_in_update(self):
        source = "Product.objects.update(qty_on_hand=Decimal('5'))\n"
        violations = self._scan_source(source, "<snippet>")
        self.assertEqual(len(violations), 1)
        self.assertIn("keyword argument", violations[0][1])

    def test_scan_flags_keyword_arg_in_create(self):
        source = "Product.objects.create(qty_on_hand=Decimal('5'))\n"
        violations = self._scan_source(source, "<snippet>")
        self.assertEqual(len(violations), 1)
        self.assertIn("keyword argument", violations[0][1])

    def test_scan_flags_keyword_arg_in_product_constructor(self):
        source = "Product(qty_on_hand=Decimal('5'))\n"
        violations = self._scan_source(source, "<snippet>")
        self.assertEqual(len(violations), 1)
        self.assertIn("keyword argument", violations[0][1])

    def test_scan_flags_setattr_string_constant(self):
        source = "setattr(product, 'qty_on_hand', Decimal('5'))\n"
        violations = self._scan_source(source, "<snippet>")
        self.assertEqual(len(violations), 1)
        self.assertIn("setattr()", violations[0][1])

    def test_scan_flags_getattr_string_constant(self):
        source = "getattr(product, 'avg_buying_price')\n"
        violations = self._scan_source(source, "<snippet>")
        self.assertEqual(len(violations), 1)
        self.assertIn("getattr()", violations[0][1])

    def test_scan_flags_update_fields_string(self):
        source = "product.save(update_fields=['qty_on_hand'])\n"
        violations = self._scan_source(source, "<snippet>")
        self.assertEqual(len(violations), 1)
        self.assertIn("update_fields", violations[0][1])

    def test_scan_flags_bulk_update_fields_string(self):
        source = "Product.objects.bulk_update(objs, ['last_buying_price'])\n"
        violations = self._scan_source(source, "<snippet>")
        self.assertEqual(len(violations), 1)
        self.assertIn("bulk_update", violations[0][1])

    def test_scan_flags_sql_update_string(self):
        source = 'sql = "UPDATE catalog_product SET qty_on_hand = 5"\n'
        violations = self._scan_source(source, "<snippet>")
        self.assertEqual(len(violations), 1)
        self.assertIn("SQL UPDATE", violations[0][1])

    def test_scan_flags_f_expression_in_update(self):
        source = 'Product.objects.filter(pk=1).update(qty_on_hand=F("qty_on_hand") + 1)\n'
        violations = self._scan_source(source, "<snippet>")
        self.assertGreaterEqual(len(violations), 1)
        descs = " | ".join(d for _, d in violations)
        self.assertIn("stock field", descs)

    def test_scan_flags_value_expression_in_update(self):
        source = 'Product.objects.filter(pk=1).update(quantity=Value("qty_on_hand"))\n'
        violations = self._scan_source(source, "<snippet>")
        self.assertGreaterEqual(len(violations), 1)
        descs = " | ".join(d for _, d in violations)
        self.assertIn("stock field", descs)

    def test_scan_does_not_flag_plain_read(self):
        source = "print(product.qty_on_hand)\n"
        violations = self._scan_source(source, "<snippet>")
        self.assertEqual(violations, [])

    def test_scan_does_not_flag_comment(self):
        source = "# product.qty_on_hand = 5  # not a real write\n"
        violations = self._scan_source(source, "<snippet>")
        self.assertEqual(violations, [])

    def test_scan_does_not_flag_docstring(self):
        source = '"""This sets product.qty_on_hand = 5 but is just a docstring."""\n'
        violations = self._scan_source(source, "<snippet>")
        self.assertEqual(violations, [])

    def test_scan_does_not_flag_filter_lookup(self):
        source = "Product.objects.filter(qty_on_hand__gt=0)\n"
        violations = self._scan_source(source, "<snippet>")
        self.assertEqual(violations, [])


class TestNoNowInStockApp(TestCase):
    """Stock app modules must never default movement_date to now/today."""

    def test_movement_request_has_no_default_for_movement_date(self):
        # movement_date is a required dataclass field with no default
        from apps.stock.services import MovementRequest

        f = MovementRequest.__dataclass_fields__["movement_date"]
        self.assertIs(f.default, MISSING)
        self.assertIs(f.default_factory, MISSING)

    def test_service_uses_requested_movement_date_not_now_or_today(self):
        """StockService must use movement_date from the request, never now/today."""
        from datetime import date
        from decimal import Decimal

        from django.db import transaction

        from apps.stock.services import MovementRequest, StockService

        product = _product(product_code="NN-1")
        with transaction.atomic():
            StockService.apply_movement(
                MovementRequest(
                    product_id=product.id,
                    movement_type=OPENING,
                    quantity=Decimal("10"),
                    movement_date=date(2026, 1, 1),
                    unit_cost=Decimal("100"),
                )
            )
        movement = StockMovement.objects.get()
        self.assertEqual(movement.movement_date, date(2026, 1, 1))

    def test_no_timezone_now_date_today_datetime_now_alias_in_stock_services(self):
        """AST scan: apps/stock/services.py must not use timezone.now, date.today
        or datetime.now anywhere except the single updated_at line (allowlisted
        by text). Also flags aliases (import alias or assignment of these names)."""
        backend_dir = Path(__file__).resolve().parent.parent.parent
        services_path = backend_dir / "apps" / "stock" / "services.py"
        text = services_path.read_text(encoding="utf-8")

        # Flag any import alias or assignment of timezone.now / date.today / datetime.now
        tree = ast.parse(text, filename="apps/stock/services.py")

        class AliasVisitor(ast.NodeVisitor):
            def __init__(self):
                self.violations = []

            def visit_ImportFrom(self, node):
                for alias in node.names:
                    if node.module == "django.utils" and alias.name == "timezone" and alias.asname:
                        self.violations.append(
                            (node.lineno, f"import alias timezone as {alias.asname!r}")
                        )
                    if (
                        node.module == "datetime"
                        and alias.name in ("date", "datetime")
                        and alias.asname
                    ):
                        self.violations.append(
                            (node.lineno, f"import alias {alias.name} as {alias.asname!r}")
                        )
                self.generic_visit(node)

            def visit_Assign(self, node):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        if isinstance(node.value, ast.Attribute):
                            attr_chain = ""
                            cur = node.value
                            while isinstance(cur, ast.Attribute):
                                attr_chain = cur.attr + ("." + attr_chain if attr_chain else "")
                                cur = cur.value
                            if isinstance(cur, ast.Name):
                                full = cur.id + ("." + attr_chain if attr_chain else "")
                                if full in ("timezone.now", "date.today", "datetime.now"):
                                    self.violations.append(
                                        (node.lineno, f"assignment {target.id} = {full}")
                                    )
                self.generic_visit(node)

        visitor = AliasVisitor()
        visitor.visit(tree)
        self.assertEqual(
            visitor.violations,
            [],
            "Found banned name aliases in apps/stock/services.py:\n"
            + "\n".join(f"{ln}: {d}" for ln, d in visitor.violations),
        )

        # Flag any use of timezone.now, date.today, datetime.now except the
        # single updated_at line, which is allowlisted by text.
        now_re = re_compile(r"\b(timezone\.now|date\.today|datetime\.now)\s*\(")
        violations = []
        allowlisted_line = "updated_at=timezone.now(),"
        for line_no, line in enumerate(text.splitlines(), start=1):
            stripped = line.strip()
            if stripped == allowlisted_line:
                continue  # allowlisted by text: the single updated_at assignment
            for match in now_re.finditer(line):
                violations.append(f"{line_no}: {match.group(0)!r}")
        self.assertFalse(
            violations,
            "banned now/today calls in apps/stock/services.py outside the updated_at line:\n"
            + "\n".join(sorted(violations)),
        )


class TestNoGstOrHsnInStockApp(TestCase):
    """No tax-rule values hard-coded in the stock app."""

    def test_no_gst_rate_or_hsn_values(self):
        backend_dir = Path(__file__).resolve().parent.parent.parent
        bad_re = re_compile(r"gst_rate|hsn_code|IGST|CGST|SGST")
        violations = []
        for path in sorted((backend_dir / "apps" / "stock").glob("*.py")):
            if path.name == "test_stock_costing_unit.py":
                continue
            text = path.read_text(encoding="utf-8")
            for match in bad_re.finditer(text):
                line_no = text[: match.start()].count("\n") + 1
                violations.append(f"{path.name}:{line_no}: {match.group(0)!r}")
        self.assertFalse(
            violations,
            "tax-rule values must not appear in apps/stock:\n" + "\n".join(sorted(violations)),
        )
