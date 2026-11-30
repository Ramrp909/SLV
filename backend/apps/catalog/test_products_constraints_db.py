from decimal import Decimal

import pytest
from common.errors import GST_RATE_NOT_APPROVED
from django.core.exceptions import ValidationError
from django.db import DataError, IntegrityError
from django.test import TestCase
from testsupport.legacy_catalog import _ProductMixin

from apps.catalog.models import PackUnit, Product
from apps.core.models import GstRate

pytestmark = pytest.mark.db


class TestProductPackSizeAndUnit(_ProductMixin, TestCase):
    def test_pack_size_zero_rejected_on_model(self):
        product = self._product(pack_size=Decimal("0"), commit=False)
        with self.assertRaises(ValidationError):
            product.full_clean()

    def test_pack_size_zero_rejected_at_database(self):
        with self.assertRaises(IntegrityError):
            Product.objects.bulk_create(
                [
                    Product(
                        product_code="X-1",
                        company=self._company(),
                        product_type="T",
                        pack_size=Decimal("0"),
                        pack_unit=PackUnit.PCS,
                    )
                ]
            )

    def test_pack_size_negative_rejected_on_model(self):
        product = self._product(pack_size=Decimal("-5"), commit=False)
        with self.assertRaises(ValidationError):
            product.full_clean()

    def test_pack_size_negative_rejected_at_database(self):
        with self.assertRaises(IntegrityError):
            Product.objects.bulk_create(
                [
                    Product(
                        product_code="X-1",
                        company=self._company(),
                        product_type="T",
                        pack_size=Decimal("-1.5"),
                        pack_unit=PackUnit.PCS,
                    )
                ]
            )

    def test_unit_box_rejected_on_model(self):
        product = self._product(pack_unit="BOX", commit=False)
        with self.assertRaises(ValidationError):
            product.full_clean()

    def test_unit_box_rejected_at_database(self):
        with self.assertRaises(IntegrityError):
            Product.objects.bulk_create(
                [
                    Product(
                        product_code="X-1",
                        company=self._company(),
                        product_type="T",
                        pack_size=Decimal("1"),
                        pack_unit="BOX",
                    )
                ]
            )


class TestProductPricesAndGst(_ProductMixin, TestCase):
    def setUp(self):
        GstRate.objects.create(rate=Decimal("18.00"), label="Standard", is_active=True)
        GstRate.objects.create(rate=Decimal("5.00"), label="Low", is_active=False)

    def test_selling_price_zero_rejected(self):
        product = self._product(selling_price=Decimal("0"), commit=False)
        with self.assertRaises(ValidationError):
            product.full_clean()

    def test_selling_price_negative_rejected(self):
        product = self._product(selling_price=Decimal("-10"), commit=False)
        with self.assertRaises(ValidationError):
            product.full_clean()

    def test_selling_price_null_accepted(self):
        product = self._product(selling_price=None)
        product.full_clean()
        self.assertIsNone(product.selling_price)

    def test_gst_rate_not_approved_rejected(self):
        product = self._product(gst_rate=Decimal("99.99"), commit=False)
        with self.assertRaises(ValidationError) as ctx:
            product.full_clean()
        # validate_gst_rate() raises a non-field error, so the code lives under
        # error_dict["__all__"], not under the gst_rate field key.
        self.assertEqual(ctx.exception.error_dict["__all__"][0].code, GST_RATE_NOT_APPROVED)

    def test_gst_rate_deactivated_rejected_when_set(self):
        product = self._product(gst_rate=Decimal("5.00"), commit=False)
        with self.assertRaises(ValidationError):
            product.full_clean()

    def test_gst_rate_zero_seeded_accepted(self):
        product = self._product(gst_rate=Decimal("0.00"), commit=False)
        product.full_clean()  # 0.00 is the seeded active rate

    def test_gst_rate_150_rejected_at_database(self):
        with self.assertRaises(IntegrityError):
            Product.objects.bulk_create(
                [
                    Product(
                        product_code="X-1",
                        company=self._company(),
                        product_type="T",
                        pack_size=Decimal("1"),
                        pack_unit=PackUnit.PCS,
                        gst_rate=Decimal("150.00"),
                    )
                ]
            )

    def test_product_with_deactivated_rate_can_save_other_fields(self):
        GstRate.objects.create(rate=Decimal("12.00"), label="Twelve", is_active=True)
        product = self._product(product_code="R-1", gst_rate=Decimal("12.00"))
        GstRate.objects.filter(rate=Decimal("12.00")).update(is_active=False)
        product.selling_price = Decimal("100.00")
        product.save()
        product.refresh_from_db()
        self.assertEqual(product.selling_price, Decimal("100.00"))
        self.assertEqual(product.gst_rate, Decimal("12.00"))


class TestProductDbConstraints(_ProductMixin, TestCase):
    """Database check constraints are enforced even when save()/full_clean() are bypassed."""

    def _make(self, **kwargs):
        defaults = {
            "product_code": "DB-1",
            "company": self._company(),
            "product_type": "T",
            "pack_size": Decimal("1"),
            "pack_unit": PackUnit.PCS,
        }
        defaults.update(kwargs)
        return Product(**defaults)

    def _expect_integrity_error(self, product: Product) -> None:
        with self.assertRaises(IntegrityError):
            Product.objects.bulk_create([product])

    def test_pack_size_zero_rejected_at_database(self):
        self._expect_integrity_error(self._make(pack_size=Decimal("0")))

    def test_pack_size_negative_rejected_at_database(self):
        self._expect_integrity_error(self._make(pack_size=Decimal("-1.5")))

    def test_pack_size_0_001_accepted_at_database(self):
        Product.objects.bulk_create([self._make(pack_size=Decimal("0.001"), product_code="DB-2")])

    def test_pack_unit_box_rejected_at_database(self):
        self._expect_integrity_error(self._make(pack_unit="BOX"))

    def test_selling_price_zero_rejected_at_database(self):
        self._expect_integrity_error(self._make(selling_price=Decimal("0")))

    def test_selling_price_negative_rejected_at_database(self):
        self._expect_integrity_error(self._make(selling_price=Decimal("-10")))

    def test_selling_price_0_01_accepted_at_database(self):
        Product.objects.bulk_create(
            [self._make(selling_price=Decimal("0.01"), product_code="DB-2")]
        )

    def test_min_stock_negative_rejected_at_database(self):
        self._expect_integrity_error(self._make(min_stock=Decimal("-1")))

    def test_min_stock_zero_accepted_at_database(self):
        Product.objects.bulk_create([self._make(min_stock=Decimal("0"), product_code="DB-2")])

    def test_avg_buying_price_negative_rejected_at_database(self):
        self._expect_integrity_error(self._make(avg_buying_price=Decimal("-1")))

    def test_avg_buying_price_zero_accepted_at_database(self):
        Product.objects.bulk_create(
            [self._make(avg_buying_price=Decimal("0"), product_code="DB-2")]
        )

    def test_last_buying_price_negative_rejected_at_database(self):
        self._expect_integrity_error(self._make(last_buying_price=Decimal("-1")))

    def test_last_buying_price_zero_accepted_at_database(self):
        Product.objects.bulk_create(
            [self._make(last_buying_price=Decimal("0"), product_code="DB-2")]
        )

    def test_gst_rate_negative_rejected_at_database(self):
        self._expect_integrity_error(self._make(gst_rate=Decimal("-0.01")))

    def test_gst_rate_above_100_rejected_at_database(self):
        self._expect_integrity_error(self._make(gst_rate=Decimal("100.01")))

    def test_gst_rate_zero_and_100_accepted_at_database(self):
        Product.objects.bulk_create([self._make(gst_rate=Decimal("0"), product_code="DB-2")])
        Product.objects.bulk_create([self._make(gst_rate=Decimal("100"), product_code="DB-3")])

    def test_product_code_empty_rejected_at_database(self):
        self._expect_integrity_error(self._make(product_code=""))

    def test_product_code_41_rejected_at_database(self):
        # The varchar(40) column rejects 41+ chars first (DataError); the
        # product_code_max_length_40 check constraint documents the limit for the
        # DB layer but is shadowed by the column type for this case.
        with self.assertRaises(DataError):
            Product.objects.bulk_create([self._make(product_code="A" * 41)])

    def test_product_code_lowercase_rejected_at_database(self):
        self._expect_integrity_error(self._make(product_code="db-1"))

    def test_product_code_untrimmed_rejected_at_database(self):
        self._expect_integrity_error(self._make(product_code=" DB-1 "))

    def test_product_code_length_40_accepted_at_database(self):
        Product.objects.bulk_create([self._make(product_code="A" * 40)])
