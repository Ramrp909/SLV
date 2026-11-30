import pytest
from django.db import connection, transaction
from django.test import TestCase
from testsupport.legacy_catalog import _company, _gst_rate, _product

from apps.catalog.models import Company, Product

pytestmark = pytest.mark.db


class TestProductTrigramIndexes(TestCase):
    """pg_trgm indexes from migration 0004 must exist and be used by icontains queries."""

    @classmethod
    def setUpTestData(cls):
        _gst_rate("18.00", "Standard", True)
        for i in range(25):
            _product(
                product_code=f"TRG-{i:02d}",
                product_type=f"Walmasta {i}%",
                sub_type=f"Sub{i}",
                sub_sub_type=f"SS{i}",
                category=f"Cat{i}",
                company=_company(name=f"Trigram Co {i}"),
            )

    def test_pg_trgm_extension_installed(self):
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm'")
            self.assertEqual(cursor.fetchone(), (1,))

    def test_trgm_indexes_exist(self):
        expected = [
            "cat_prod_code_trgm_idx",
            "cat_prod_type_trgm_idx",
            "cat_prod_sub_type_trgm_idx",
            "cat_prod_sub_sub_type_trgm_idx",
            "cat_prod_category_trgm_idx",
            "catalog_company_name_trgm_idx",
        ]
        with connection.cursor() as cursor:
            cursor.execute("SELECT indexname FROM pg_indexes WHERE schemaname = 'public'")
            existing = {row[0] for row in cursor.fetchall()}
        for name in expected:
            self.assertIn(name, existing, f"Index {name} not found in pg_indexes")

    def test_trgm_index_definitions(self):
        expected = [
            "cat_prod_code_trgm_idx",
            "cat_prod_type_trgm_idx",
            "cat_prod_sub_type_trgm_idx",
            "cat_prod_sub_sub_type_trgm_idx",
            "cat_prod_category_trgm_idx",
            "catalog_company_name_trgm_idx",
        ]
        with connection.cursor() as cursor:
            for idx_name in expected:
                cursor.execute(
                    "SELECT indexdef FROM pg_indexes WHERE schemaname = 'public' "
                    "AND indexname = %s",
                    [idx_name],
                )
                row = cursor.fetchone()
                self.assertIsNotNone(row, f"Index {idx_name} not found")
                indexdef = row[0]
                self.assertIn("gin_trgm_ops", indexdef, f"Index {idx_name} missing gin_trgm_ops")
                self.assertIn(
                    "upper(",
                    indexdef,
                    f"Index {idx_name} missing upper( expression",
                )

    def _assert_index_used(self, field, lookup_value, expected_index):
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("SET LOCAL enable_seqscan = off")
        if field == "company__name":
            qs = Company.objects.filter(name__icontains=lookup_value)
        else:
            qs = Product.objects.filter(**{f"{field}__icontains": lookup_value})
        compiler = qs.query.get_compiler(connection.alias)
        sql, params = compiler.as_sql()
        with connection.cursor() as cursor:
            cursor.execute("EXPLAIN " + sql, params)
            plan = "\n".join(row[0] for row in cursor.fetchall())
        self.assertIn(
            expected_index,
            plan,
            f"Expected index {expected_index} not used for {field}__icontains. Plan:\n{plan}",
        )

    def test_index_used_for_product_code_icontains(self):
        self._assert_index_used("product_code", "TRG", "cat_prod_code_trgm_idx")

    def test_index_used_for_product_type_icontains(self):
        self._assert_index_used("product_type", "Walmasta", "cat_prod_type_trgm_idx")

    def test_index_used_for_sub_type_icontains(self):
        self._assert_index_used("sub_type", "Sub", "cat_prod_sub_type_trgm_idx")

    def test_index_used_for_sub_sub_type_icontains(self):
        self._assert_index_used("sub_sub_type", "SS", "cat_prod_sub_sub_type_trgm_idx")

    def test_index_used_for_category_icontains(self):
        self._assert_index_used("category", "Cat", "cat_prod_category_trgm_idx")

    def test_index_used_for_company_name_icontains(self):
        self._assert_index_used("company__name", "Trigram", "catalog_company_name_trgm_idx")
