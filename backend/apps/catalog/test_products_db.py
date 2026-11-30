import uuid
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import transaction
from django.test import TestCase
from testsupport.legacy_catalog import (
    _company,
    _gst_rate,
    _product,
    _ProductMixin,
)

from apps.catalog.models import Company, PackUnit, Product
from apps.catalog.serializers import CompanySerializer
from apps.catalog.services import CompanyService, ProductService
from apps.core.models import AuditLog, GstRate

pytestmark = pytest.mark.db

User = get_user_model()


def _audit_user(username=None):
    if username is None:
        username = f"audit_actor_{uuid.uuid4().hex[:8]}"
    return User.objects.create_user(username=username, password="SecurePass123!")


class _FakeRequest:
    """Minimal request-like object carrying .user and .META for AuditService."""

    def __init__(self, user=None, remote_addr="127.0.0.1"):
        self.user = user
        self.META = {"REMOTE_ADDR": remote_addr}


pytestmark = pytest.mark.db


class TestProductBillingReady(_ProductMixin, TestCase):
    def setUp(self):
        GstRate.objects.create(rate=Decimal("18.00"), label="Standard", is_active=True)

    def test_not_billing_ready_with_required_fields_only(self):
        product = self._product()
        self.assertFalse(product.billing_ready)

    def test_billing_ready_when_all_set(self):
        product = self._product(
            selling_price=Decimal("450.00"),
            gst_rate=Decimal("18.00"),
            hsn_code="3208",
        )
        self.assertTrue(product.billing_ready)

    def test_not_billing_ready_missing_each_part(self):
        self.assertFalse(
            self._product(
                product_code="N-1", selling_price=None, gst_rate=Decimal("18.00"), hsn_code="3208"
            ).billing_ready
        )
        self.assertFalse(
            self._product(
                product_code="N-2", selling_price=Decimal("450.00"), gst_rate=None, hsn_code="3208"
            ).billing_ready
        )
        self.assertFalse(
            self._product(
                product_code="N-3",
                selling_price=Decimal("450.00"),
                gst_rate=Decimal("18.00"),
                hsn_code="",
            ).billing_ready
        )
        product = self._product(
            product_code="N-4",
            selling_price=Decimal("0"),
            gst_rate=Decimal("18.00"),
            hsn_code="3208",
            commit=False,
        )
        self.assertFalse(product.billing_ready)

    def test_not_billing_ready_when_rate_deactivated_later(self):
        product = self._product(
            selling_price=Decimal("450.00"), gst_rate=Decimal("18.00"), hsn_code="3208"
        )
        self.assertTrue(product.billing_ready)
        GstRate.objects.filter(rate=Decimal("18.00")).update(is_active=False)
        self.assertFalse(product.billing_ready)

    def test_objects_billing_ready_and_not_billing_ready(self):
        ready = self._product(
            product_code="R-1",
            selling_price=Decimal("100"),
            gst_rate=Decimal("18.00"),
            hsn_code="3208",
        )
        not_ready_1 = self._product(product_code="R-2")  # no price/gst/hsn
        not_ready_2 = self._product(
            product_code="R-3", selling_price=Decimal("100"), hsn_code="3208"
        )  # no gst
        not_ready_3 = self._product(
            product_code="R-4", selling_price=Decimal("100"), gst_rate=Decimal("18.00")
        )  # no hsn

        ready_qs = Product.objects.billing_ready()
        self.assertEqual(set(ready_qs.values_list("product_code", flat=True)), {ready.product_code})

        not_ready_qs = Product.objects.not_billing_ready()
        codes = set(not_ready_qs.values_list("product_code", flat=True))
        self.assertIn(not_ready_1.product_code, codes)
        self.assertIn(not_ready_2.product_code, codes)
        self.assertIn(not_ready_3.product_code, codes)
        self.assertNotIn(ready.product_code, codes)


class TestProductDuplicateVariants(_ProductMixin, TestCase):
    def test_find_duplicate_variants_finds_same_variant_another_code(self):
        original = self._product(
            product_code="V-1",
            product_type="Walmasta",
            sub_type="P1",
            pack_size=Decimal("20"),
            pack_unit=PackUnit.LTR,
        )
        duplicate = self._product(
            product_code="V-2",
            product_type="walmasta ",
            sub_type=" p1 ",
            pack_size=Decimal("20"),
            pack_unit=PackUnit.LTR,
        )
        variants = original.find_duplicate_variants()
        self.assertIn(duplicate, variants)

    def test_find_duplicate_variants_ignores_different_size(self):
        original = self._product(
            product_code="V-1", pack_size=Decimal("20"), pack_unit=PackUnit.LTR
        )
        self._product(product_code="V-2", pack_size=Decimal("10"), pack_unit=PackUnit.LTR)
        variants = original.find_duplicate_variants()
        self.assertEqual(list(variants), [])

    def test_find_duplicate_variants_excludes_self(self):
        original = self._product(product_code="V-1")
        variants = original.find_duplicate_variants()
        self.assertEqual(list(variants), [])

    def test_saving_duplicate_variant_is_allowed(self):
        self._product(
            product_code="V-1",
            product_type="Walmasta",
            pack_size=Decimal("20"),
            pack_unit=PackUnit.LTR,
        )
        product = self._product(
            product_code="V-2",
            product_type="Walmasta",
            pack_size=Decimal("20"),
            pack_unit=PackUnit.LTR,
        )
        self.assertEqual(product.product_code, "V-2")

    def test_find_duplicate_variants_treats_20_and_20_000_as_same(self):
        # Decimal("20") and Decimal("20.000") are numerically equal; PostgreSQL
        # stores both as the same DECIMAL value, so they are one variant.
        original = self._product(
            product_code="E-1", pack_size=Decimal("20"), pack_unit=PackUnit.LTR
        )
        duplicate = self._product(
            product_code="E-2", pack_size=Decimal("20.000"), pack_unit=PackUnit.LTR
        )
        variants = original.find_duplicate_variants()
        self.assertIn(duplicate, variants)


class TestProductDeactivate(_ProductMixin, TestCase):
    def test_delete_raises(self):
        product = self._product()
        with self.assertRaises(ValidationError):
            product.delete()
        self.assertTrue(Product.objects.filter(pk=product.pk).exists())

    def test_queryset_delete_raises(self):
        product = self._product()
        with self.assertRaises(ValidationError):
            Product.objects.filter(pk=product.pk).delete()
        self.assertTrue(Product.objects.filter(pk=product.pk).exists())

    def test_deactivate_and_activate(self):
        product = self._product()
        from apps.catalog.services import activate_product, deactivate_product

        deactivate_product(product)
        product.refresh_from_db()
        self.assertFalse(product.is_active)

        activate_product(product)
        product.refresh_from_db()
        self.assertTrue(product.is_active)

    def test_bulk_create_still_works(self):
        products = [
            Product(
                product_code="B-1",
                company=self._company(),
                product_type="T",
                pack_size=Decimal("1"),
                pack_unit=PackUnit.PCS,
            ),
            Product(
                product_code="B-2",
                company=self._company(),
                product_type="T",
                pack_size=Decimal("1"),
                pack_unit=PackUnit.PCS,
            ),
        ]
        created = Product.objects.bulk_create(products)
        self.assertEqual(len(created), 2)


class TestCompanyService(TestCase):
    """Direct tests of CompanyService audit behaviour (T-201 restored contract)."""

    def setUp(self):
        self.CompanySerializer = CompanySerializer

    def _serializer(self, instance=None, data=None, partial=False):
        return self.CompanySerializer(instance, data=data, partial=partial)

    # a. create writes exactly one entry; after holds all seven fields; before empty.
    def test_create_writes_one_entry_with_all_seven_fields(self):
        user = _audit_user()
        request = _FakeRequest(user=user)
        serializer = self._serializer(
            data={
                "name": "Acme Paints",
                "phone": "+91 98765 43210",
                "address": "1 Main St",
                "gstin": "06AAAPC0000Q1ZS",
                "notes": "supplier",
                "is_local": True,
                "is_active": True,
            }
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        before = AuditLog.objects.count()
        company = CompanyService.create_company(serializer, request)
        self.assertEqual(AuditLog.objects.count(), before + 1)
        entry = AuditLog.objects.filter(action="company.created").order_by("-id").first()
        self.assertEqual(entry.entity_type, "Company")
        self.assertEqual(entry.entity_id, str(company.id))
        self.assertIsNone(entry.before_json)
        after = entry.after_json
        for field in ("name", "phone", "address", "gstin", "notes", "is_local", "is_active"):
            self.assertIn(field, after)
        self.assertEqual(after["name"], "Acme Paints")
        self.assertEqual(after["phone"], "9876543210")
        self.assertEqual(after["gstin"], "06AAAPC0000Q1ZS")
        self.assertEqual(after["address"], "1 Main St")
        self.assertEqual(after["notes"], "supplier")
        self.assertTrue(after["is_local"])
        self.assertTrue(after["is_active"])
        self.assertEqual(entry.actor_id, user.id)
        self.assertEqual(entry.actor_username, user.username)
        self.assertEqual(entry.ip_address, "127.0.0.1")

    # b. update that changes only gstin writes one entry showing the gstin change.
    def test_update_only_gstin_writes_entry_showing_gstin_change(self):
        company = Company.objects.create(name="Beta Co", gstin="06AAAPC0000Q1ZS")
        user = _audit_user()
        request = _FakeRequest(user=user)
        serializer = self._serializer(company, data={"gstin": "27AAPFU0939R1ZB"}, partial=True)
        self.assertTrue(serializer.is_valid(), serializer.errors)
        before = AuditLog.objects.count()
        CompanyService.update_company(company, serializer, request)
        self.assertEqual(AuditLog.objects.count(), before + 1)
        entry = AuditLog.objects.filter(action="company.updated").order_by("-id").first()
        self.assertEqual(entry.before_json["gstin"], "06AAAPC0000Q1ZS")
        self.assertEqual(entry.after_json["gstin"], "27AAPFU0939R1ZB")

    # c. same for only address, only is_local, only name, only phone, only notes.
    def test_update_each_field_writes_entry_with_before_after(self):
        cases = [
            ("address", "1 Main St", "2 Main St"),
            ("is_local", False, True),
            ("name", "Gamma Corp", "Gamma Corp Ltd"),
            ("phone", "9876543210", "9876543211"),
            ("notes", "old note", "new note"),
        ]
        for index, (field, old, new) in enumerate(cases):
            with self.subTest(field=field):
                company = Company.objects.create(name=f"Co-{index}-{field}")
                setattr(company, field, old)
                company.save()
                old_stored = getattr(company, field)
                user = _audit_user()
                request = _FakeRequest(user=user)
                serializer = self._serializer(company, data={field: new}, partial=True)
                self.assertTrue(serializer.is_valid(), serializer.errors)
                before_count = AuditLog.objects.count()
                CompanyService.update_company(company, serializer, request)
                self.assertEqual(AuditLog.objects.count(), before_count + 1)
                entry = AuditLog.objects.filter(action="company.updated").order_by("-id").first()
                company.refresh_from_db()
                new_stored = getattr(company, field)
                self.assertEqual(entry.before_json[field], old_stored)
                self.assertEqual(entry.after_json[field], new_stored)

    # d. an update that changes nothing writes NO entry.
    def test_update_no_changes_writes_no_entry(self):
        company = Company.objects.create(name="Delta", phone="9999999999")
        user = _audit_user()
        request = _FakeRequest(user=user)
        serializer = self._serializer(company, data={"name": "Delta", "phone": "9999999999"})
        self.assertTrue(serializer.is_valid(), serializer.errors)
        before_count = AuditLog.objects.count()
        CompanyService.update_company(company, serializer, request)
        self.assertEqual(AuditLog.objects.count(), before_count)

    # e. before and after of company.updated contain all seven fields.
    def test_updated_entry_contains_all_seven_fields(self):
        company = Company.objects.create(
            name="Echo",
            phone="1111111111",
            address="1 St",
            gstin="06AAAPC0000Q1ZS",
            notes="old",
            is_local=False,
            is_active=True,
        )
        user = _audit_user()
        request = _FakeRequest(user=user)
        payload = {
            "name": "Echo",
            "phone": "2222222222",
            "address": "2 St",
            "gstin": "27AAPFU0939R1ZB",
            "notes": "new",
            "is_local": True,
            "is_active": False,
        }
        serializer = self._serializer(company, data=payload)
        self.assertTrue(serializer.is_valid(), serializer.errors)
        CompanyService.update_company(company, serializer, request)
        entry = AuditLog.objects.filter(action="company.updated").order_by("-id").first()
        for field in ("name", "phone", "address", "gstin", "notes", "is_local", "is_active"):
            self.assertIn(field, entry.before_json, f"{field} missing from before_json")
            self.assertIn(field, entry.after_json, f"{field} missing from after_json")

    # f. deactivating an active company writes one deactivated entry.
    def test_deactivate_active_writes_one_deactivated_entry(self):
        company = Company.objects.create(name="Foxtrot", is_active=True)
        user = _audit_user()
        request = _FakeRequest(user=user)
        before_count = AuditLog.objects.filter(action="company.deactivated").count()
        CompanyService.deactivate_company(company, request)
        self.assertEqual(
            AuditLog.objects.filter(action="company.deactivated").count(), before_count + 1
        )
        entry = AuditLog.objects.filter(action="company.deactivated").order_by("-id").first()
        self.assertEqual(entry.before_json, {"is_active": True})
        self.assertEqual(entry.after_json, {"is_active": False})
        company.refresh_from_db()
        self.assertFalse(company.is_active)

    # g. deactivating an already inactive company writes NO entry.
    def test_deactivate_already_inactive_writes_no_entry(self):
        company = Company.objects.create(name="Golf", is_active=False)
        user = _audit_user()
        request = _FakeRequest(user=user)
        before_count = AuditLog.objects.filter(action="company.deactivated").count()
        result = CompanyService.deactivate_company(company, request)
        self.assertEqual(
            AuditLog.objects.filter(action="company.deactivated").count(), before_count
        )
        self.assertIs(result, company)
        self.assertFalse(result.is_active)

    # h. activating an inactive company writes one entry; activating an active one writes none.
    def test_activate_inactive_writes_one_activated_entry(self):
        company = Company.objects.create(name="Hotel", is_active=False)
        user = _audit_user()
        request = _FakeRequest(user=user)
        before_count = AuditLog.objects.filter(action="company.activated").count()
        CompanyService.activate_company(company, request)
        self.assertEqual(
            AuditLog.objects.filter(action="company.activated").count(), before_count + 1
        )
        entry = AuditLog.objects.filter(action="company.activated").order_by("-id").first()
        self.assertEqual(entry.before_json, {"is_active": False})
        self.assertEqual(entry.after_json, {"is_active": True})
        company.refresh_from_db()
        self.assertTrue(company.is_active)

    def test_activate_already_active_writes_no_entry(self):
        company = Company.objects.create(name="India", is_active=True)
        user = _audit_user()
        request = _FakeRequest(user=user)
        before_count = AuditLog.objects.filter(action="company.activated").count()
        CompanyService.activate_company(company, request)
        self.assertEqual(AuditLog.objects.filter(action="company.activated").count(), before_count)
        company.refresh_from_db()
        self.assertTrue(company.is_active)

    # i. the audit entry is written in the same transaction (rollback on failure).
    def test_audit_entry_in_same_transaction_rolls_back(self):
        company = Company.objects.create(name="Juniper", is_active=True)
        user = _audit_user()
        request = _FakeRequest(user=user)
        from django.db import transaction

        try:
            with transaction.atomic():
                CompanyService.deactivate_company(company, request)
                raise RuntimeError("boom")
        except RuntimeError:
            pass
        company.refresh_from_db()
        self.assertTrue(company.is_active)
        self.assertEqual(AuditLog.objects.filter(action="company.deactivated").count(), 0)

    # j. actor and request address are recorded when a request is given; None is safe.
    def test_actor_and_ip_recorded_with_request_and_none_without(self):
        user = _audit_user()
        company = Company.objects.create(name="Kilo", is_active=True)
        request = _FakeRequest(user=user, remote_addr="10.0.0.5")
        CompanyService.deactivate_company(company, request)
        entry = AuditLog.objects.filter(action="company.deactivated").order_by("-id").first()
        self.assertEqual(entry.actor_id, user.id)
        self.assertEqual(entry.actor_username, user.username)
        self.assertEqual(entry.ip_address, "10.0.0.5")

        company2 = Company.objects.create(name="Lima", is_active=True)
        CompanyService.deactivate_company(company2, None)
        entry2 = AuditLog.objects.filter(action="company.deactivated").order_by("-id").first()
        self.assertIsNone(entry2.actor_id)
        self.assertIsNone(entry2.actor_username)
        self.assertEqual(entry2.ip_address, "127.0.0.1")


class TestProductActivateDeactivateNoAudit(TestCase):
    """deactivate_product / activate_product only flip is_active and write no audit entry."""

    def test_deactivate_product_flips_only_is_active_no_audit(self):
        from apps.catalog.services import deactivate_product

        product = Product.objects.create(
            product_code="Z-1",
            company=Company.objects.create(name="Milo"),
            product_type="T",
            pack_size=Decimal("1"),
            pack_unit=PackUnit.PCS,
        )
        before = AuditLog.objects.count()
        deactivate_product(product)
        product.refresh_from_db()
        self.assertFalse(product.is_active)
        self.assertEqual(AuditLog.objects.count(), before)

    def test_activate_product_flips_only_is_active_no_audit(self):
        from apps.catalog.services import activate_product

        product = Product.objects.create(
            product_code="Z-2",
            company=Company.objects.create(name="Nilo"),
            product_type="T",
            pack_size=Decimal("1"),
            pack_unit=PackUnit.PCS,
            is_active=False,
        )
        before = AuditLog.objects.count()
        activate_product(product)
        product.refresh_from_db()
        self.assertTrue(product.is_active)
        self.assertEqual(AuditLog.objects.count(), before)


class TestProductService(TestCase):
    """Direct tests of ProductService audit behaviour."""

    def setUp(self):
        _gst_rate("18.00", "Standard", True)
        self.company = _company()

    def _serializer(self, instance=None, data=None, partial=False):
        from apps.catalog.serializers import ProductSerializer

        return ProductSerializer(instance, data=data, partial=partial)

    def test_create_writes_one_entry_with_all_fields(self):
        serializer = self._serializer(
            data={
                "product_code": "ACME-1",
                "company": self.company.id,
                "product_type": "Walmasta",
                "pack_size": "20",
                "pack_unit": "LTR",
                "selling_price": "100.00",
                "gst_rate": "18.00",
                "hsn_code": "3208",
            }
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        before = AuditLog.objects.count()
        product = ProductService.create_product_with_audit(serializer, None)
        self.assertEqual(AuditLog.objects.count(), before + 1)
        entry = AuditLog.objects.filter(action="product.created").order_by("-id").first()
        self.assertIsNone(entry.before_json)
        after = entry.after_json
        for field in (
            "product_code",
            "company",
            "category",
            "product_type",
            "sub_type",
            "sub_sub_type",
            "description",
            "pack_size",
            "pack_unit",
            "qty_on_hand",
            "avg_buying_price",
            "last_buying_price",
            "selling_price",
            "gst_rate",
            "hsn_code",
            "min_stock",
            "allow_fractional_qty",
            "track_stock",
            "custom_fields",
            "is_active",
        ):
            self.assertIn(field, after, f"{field} missing from after_json")
        self.assertEqual(entry.entity_type, "Product")
        self.assertEqual(entry.entity_id, str(product.id))

    def test_update_writes_entry_before_after_all_fields(self):
        product = _product(company=self.company, product_code="UPD-1")
        from apps.catalog.serializers import ProductSerializer

        serializer = ProductSerializer(
            product, data={"selling_price": "250.00", "notes": "n"}, partial=True
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        before = AuditLog.objects.count()
        ProductService.update_product_with_audit(product, serializer, None)
        self.assertEqual(AuditLog.objects.count(), before + 1)
        entry = AuditLog.objects.filter(action="product.updated").order_by("-id").first()
        self.assertEqual(entry.before_json["selling_price"], None)
        self.assertEqual(entry.after_json["selling_price"], "250.00")

    def test_update_no_changes_writes_no_entry(self):
        product = _product(company=self.company, product_code="UPD-2")
        from apps.catalog.serializers import ProductSerializer

        serializer = ProductSerializer(
            product, data={"product_code": product.product_code}, partial=True
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        before = AuditLog.objects.count()
        ProductService.update_product_with_audit(product, serializer, None)
        self.assertEqual(AuditLog.objects.count(), before)

    def test_audit_entry_rolls_back_with_failed_save(self):
        product = _product(company=self.company, product_code="ROLL-1")
        from apps.catalog.serializers import ProductSerializer

        serializer = ProductSerializer(product, data={"selling_price": "250.00"}, partial=True)
        self.assertTrue(serializer.is_valid(), serializer.errors)
        try:
            with transaction.atomic():
                ProductService.update_product_with_audit(product, serializer, None)
                raise RuntimeError("boom")
        except RuntimeError:
            pass
        product.refresh_from_db()
        self.assertEqual(AuditLog.objects.filter(action="product.updated").count(), 0)
        self.assertIsNone(product.selling_price)
