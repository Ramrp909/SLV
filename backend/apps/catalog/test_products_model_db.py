from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.test import TestCase
from testsupport.legacy_catalog import _ProductMixin

from apps.catalog.models import Company, PackUnit, Product

pytestmark = pytest.mark.db


class TestProductRequiredFields(_ProductMixin, TestCase):
    """A product with only the five required fields must save."""

    def test_only_required_fields_save(self):
        product = self._product()
        self.assertEqual(product.product_code, "BGR-WM-P1-20L")
        self.assertEqual(product.qty_on_hand, Decimal("0"))
        self.assertTrue(product.track_stock)
        self.assertTrue(product.is_active)
        self.assertFalse(product.allow_fractional_qty)
        self.assertIsNone(product.selling_price)
        self.assertIsNone(product.gst_rate)
        self.assertIsNone(product.hsn_code)
        self.assertFalse(product.billing_ready)

    def test_optional_fields_can_be_left_blank(self):
        company = self._company()
        product = Product.objects.create(
            product_code="X-1",
            company=company,
            product_type="Walmasta",
            pack_size=Decimal("1"),
            pack_unit=PackUnit.PCS,
        )
        self.assertIsNone(product.category)
        self.assertIsNone(product.sub_type)
        self.assertIsNone(product.sub_sub_type)
        self.assertIsNone(product.description)
        self.assertIsNone(product.selling_price)
        self.assertIsNone(product.gst_rate)
        self.assertIsNone(product.hsn_code)
        self.assertIsNone(product.min_stock)
        self.assertIsNone(product.avg_buying_price)
        self.assertIsNone(product.last_buying_price)
        self.assertEqual(product.custom_fields, {})


class TestProductCode(_ProductMixin, TestCase):
    def test_code_uppercased_and_trimmed_on_save(self):
        product = self._product(product_code=" bgr-wm-p1-20l ")
        self.assertEqual(product.product_code, "BGR-WM-P1-20L")

    def test_code_uppercased_and_trimmed_on_full_clean(self):
        product = Product(
            product_code=" bgr-wm ",
            company=self._company(),
            product_type="T",
            pack_size=Decimal("1"),
            pack_unit=PackUnit.PCS,
        )
        product.full_clean()
        self.assertEqual(product.product_code, "BGR-WM")

    def test_code_with_space_rejected(self):
        product = self._product(product_code="BGR WM", commit=False)
        with self.assertRaises(ValidationError):
            product.full_clean()

    def test_code_with_dot_rejected(self):
        product = self._product(product_code="BGR.WM", commit=False)
        with self.assertRaises(ValidationError):
            product.full_clean()

    def test_code_with_underscore_rejected(self):
        product = self._product(product_code="BGR_WM", commit=False)
        with self.assertRaises(ValidationError):
            product.full_clean()

    def test_41_character_code_rejected(self):
        product = self._product(product_code="A" * 41, commit=False)
        with self.assertRaises(ValidationError):
            product.full_clean()

    def test_duplicate_code_differing_by_case_rejected_on_full_clean(self):
        self._product(product_code="BGR-WM-20L")
        product = self._product(product_code="bgr-wm-20l", commit=False)
        with self.assertRaises(ValidationError) as ctx:
            product.full_clean()
        self.assertIn("product_code", ctx.exception.error_dict)
        # Django does not propagate the code argument to dict-based field errors,
        # so DUPLICATE_PRODUCT_CODE is not available via error_dict[field][0].code
        # after clean()/full_clean(). The code is set at source but dropped on the
        # dict re-wrap; T-203 must map this case without relying on that code.
        self.assertIsNone(ctx.exception.error_dict["product_code"][0].code)

    def test_duplicate_code_differing_by_case_rejected_at_database_level(self):
        self._product(product_code="BGR-WM-20L")
        with self.assertRaises(IntegrityError):
            Product.objects.bulk_create(
                [
                    Product(
                        product_code="bgr-wm-20l",
                        company=Company.objects.create(name="Beta"),
                        product_type="Walmasta",
                        pack_size=Decimal("10"),
                        pack_unit=PackUnit.LTR,
                    )
                ]
            )

    def test_unique_code_differing_by_case_is_allowed(self):
        self._product(product_code="BGR-WM-20L")
        product = self._product(product_code="bgr-wm-20M", commit=False)
        product.full_clean()  # different code, should pass
        self.assertEqual(product.product_code, "BGR-WM-20M")


class TestProductLabels(_ProductMixin, TestCase):
    def test_label_canonicalisation_adopts_existing_spelling(self):
        self._product(product_code="A-1", product_type="Walmasta")
        product = self._product(product_code="A-2", product_type="WALMASTA ")
        self.assertEqual(product.product_type, "Walmasta")

    def test_sub_type_canonicalisation(self):
        self._product(product_code="A-1", sub_type="P1")
        product = self._product(product_code="A-2", sub_type=" p1 ")
        self.assertEqual(product.sub_type, "P1")

    def test_sub_sub_type_canonicalisation(self):
        self._product(product_code="A-1", sub_sub_type="Matt")
        product = self._product(product_code="A-2", sub_sub_type=" MATT ")
        self.assertEqual(product.sub_sub_type, "Matt")

    def test_category_canonicalisation(self):
        self._product(product_code="A-1", category="Interiors")
        product = self._product(product_code="A-2", category="  interiors  ")
        self.assertEqual(product.category, "Interiors")

    def test_new_label_spelling_is_kept_when_none_exists(self):
        product = self._product(product_code="A-1", product_type="NewPaint")
        self.assertEqual(product.product_type, "NewPaint")

    def test_sequential_canonicalisation_adopts_first_stored_spelling(self):
        # Labels repeat by design; the first stored spelling wins for subsequent
        # case-insensitive writers (see canonicalize_label limitation).
        self._product(product_code="S-1", product_type="Satin Finish")
        product = self._product(product_code="S-2", product_type="SATIN finish ")
        self.assertEqual(product.product_type, "Satin Finish")


class TestProductHsn(_ProductMixin, TestCase):
    def test_hsn_invalid_chars_rejected(self):
        product = self._product(hsn_code="12ab", commit=False)
        with self.assertRaises(ValidationError):
            product.full_clean()

    def test_hsn_too_short_rejected(self):
        product = self._product(hsn_code="1", commit=False)
        with self.assertRaises(ValidationError):
            product.full_clean()

    def test_hsn_too_long_rejected(self):
        product = self._product(hsn_code="123456789", commit=False)
        with self.assertRaises(ValidationError):
            product.full_clean()

    def test_hsn_valid_accepted(self):
        for hsn in ("3208", "32089090"):
            product = self._product(hsn_code=hsn, commit=False)
            product.full_clean()

    def test_hsn_empty_accepted(self):
        product = self._product(hsn_code="")
        self.assertEqual(product.hsn_code, "")


class TestProductMinStock(_ProductMixin, TestCase):
    def test_min_stock_negative_rejected(self):
        product = self._product(min_stock=Decimal("-1"), commit=False)
        with self.assertRaises(ValidationError):
            product.full_clean()

    def test_min_stock_zero_accepted(self):
        product = self._product(min_stock=Decimal("0"))
        self.assertEqual(product.min_stock, Decimal("0"))


class TestProductStockFieldsReadOnly(_ProductMixin, TestCase):
    def test_stock_fields_are_not_editable(self):
        for field in ("qty_on_hand", "avg_buying_price", "last_buying_price"):
            self.assertFalse(Product._meta.get_field(field).editable)

    def test_full_clean_accepts_unchanged_stock_fields(self):
        product = self._product()
        product.full_clean()  # stock fields present but unchanged should not fail


class TestProductCustomFields(_ProductMixin, TestCase):
    def test_custom_fields_dict_accepted(self):
        product = self._product(custom_fields={"finish": "matt"})
        self.assertEqual(product.custom_fields, {"finish": "matt"})

    def test_custom_fields_list_rejected(self):
        product = self._product(custom_fields=["a", "b"], commit=False)
        with self.assertRaises(ValidationError):
            product.full_clean()

    def test_custom_fields_string_rejected(self):
        product = self._product(custom_fields="not an object", commit=False)
        with self.assertRaises(ValidationError):
            product.full_clean()

    def test_custom_fields_defaults_to_empty_dict(self):
        product = self._product()
        self.assertEqual(product.custom_fields, {})


class TestProductDisplayName(_ProductMixin, TestCase):
    def test_display_name_full(self):
        product = self._product(
            product_code="D-1",
            product_type="Walmasta",
            sub_type="P1",
            pack_size=Decimal("20.000"),
            pack_unit=PackUnit.LTR,
        )
        self.assertEqual(product.display_name(), "Walmasta P1 20 LTR")

    def test_display_name_with_company(self):
        product = self._product(
            product_code="D-2",
            product_type="Walmasta",
            sub_type="P1",
            pack_size=Decimal("20"),
            pack_unit=PackUnit.LTR,
        )
        self.assertEqual(product.display_name(include_company=True), "Berger Walmasta P1 20 LTR")

    def test_display_name_without_sub_types(self):
        product = self._product(
            product_code="D-3",
            product_type="Blade",
            pack_size=Decimal("1"),
            pack_unit=PackUnit.PCS,
        )
        self.assertEqual(product.display_name(), "Blade 1 PCS")

    def test_display_name_with_sub_sub_type(self):
        product = self._product(
            product_code="D-4",
            product_type="Sandpaper",
            sub_type="120",
            sub_sub_type="Waterproof",
            pack_size=Decimal("1"),
            pack_unit=PackUnit.PCS,
        )
        self.assertEqual(product.display_name(), "Sandpaper 120 Waterproof 1 PCS")


class TestProductPrecision(_ProductMixin, TestCase):
    def test_decimal_field_max_digits_and_decimal_places(self):
        expected = {
            "pack_size": (10, 3),
            "selling_price": (12, 2),
            "gst_rate": (5, 2),
            "min_stock": (10, 3),
            "qty_on_hand": (10, 3),
            "avg_buying_price": (14, 4),
            "last_buying_price": (14, 4),
        }
        for field_name, (max_digits, decimal_places) in expected.items():
            field = Product._meta.get_field(field_name)
            with self.subTest(field=field_name):
                self.assertEqual(field.max_digits, max_digits)
                self.assertEqual(field.decimal_places, decimal_places)

    def test_decimal_values_round_trip_through_database(self):
        cases = [
            ("pack_size", Decimal("12.345"), Decimal("12.345")),
            ("selling_price", Decimal("99.99"), Decimal("99.99")),
            ("gst_rate", Decimal("18.00"), Decimal("18.00")),
            ("min_stock", Decimal("5.000"), Decimal("5.000")),
            ("qty_on_hand", Decimal("0"), Decimal("0")),
            ("avg_buying_price", Decimal("1234.5678"), Decimal("1234.5678")),
            ("last_buying_price", Decimal("1234.5678"), Decimal("1234.5678")),
        ]
        for i, (field_name, value, stored) in enumerate(cases):
            product = self._product(product_code=f"P-{i}", **{field_name: value})
            product.refresh_from_db()
            with self.subTest(field=field_name):
                self.assertEqual(getattr(product, field_name), stored)

    def test_too_many_decimals_are_rounded_not_rejected(self):
        # A value with more decimals than the field's decimal_places is rounded by
        # the database (DECIMAL) on save; Model.save() does not raise ValidationError.
        # The reloaded value shows the rounded result.
        product = self._product(product_code="R-1", pack_size=Decimal("1.2345"))
        product.refresh_from_db()
        self.assertEqual(product.pack_size, Decimal("1.235"))

        product = self._product(product_code="R-2", selling_price=Decimal("10.005"))
        product.refresh_from_db()
        self.assertEqual(product.selling_price, Decimal("10.01"))
