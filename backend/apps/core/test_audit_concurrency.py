import pytest
from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.test import TransactionTestCase
from testsupport.legacy_core import User

from apps.core.models import AuditLog

pytestmark = pytest.mark.concurrency


class TestAuditLogQuerysetBlocking(TransactionTestCase):
    """Tests that queryset update, delete, bulk_update are blocked."""

    def setUp(self):
        self.user = User.objects.create_user(username="owner", password="SecurePass123!")
        AuditLog.objects.create(
            action="test.action",
            entity_type="TestModel",
            entity_id="1",
            summary="Entry 1",
        )
        AuditLog.objects.create(
            action="test.action",
            entity_type="TestModel",
            entity_id="2",
            summary="Entry 2",
        )

    def test_queryset_update_blocked(self):
        """Test that queryset.update() is blocked."""
        with self.assertRaises(ValidationError):
            AuditLog.objects.filter(entity_id="1").update(summary="Modified")

    def test_queryset_delete_blocked(self):
        """Test that queryset.delete() is blocked."""
        with self.assertRaises(ValidationError):
            AuditLog.objects.filter(entity_id="1").delete()

    def test_queryset_bulk_update_blocked(self):
        """Test that queryset.bulk_update() is blocked."""
        entries = list(AuditLog.objects.all())
        entries[0].summary = "Modified"
        with self.assertRaises(ValidationError):
            AuditLog.objects.bulk_update(entries, ["summary"])


class TestAuditLogTrigger(TransactionTestCase):
    """Tests that PostgreSQL trigger blocks UPDATE and DELETE."""

    def setUp(self):
        self.user = User.objects.create_user(username="owner", password="SecurePass123!")
        with transaction.atomic():
            self.entry = AuditLog.objects.create(
                action="test.action",
                entity_type="TestModel",
                entity_id="1",
                summary="Test summary",
            )
            self.entry_id = self.entry.id

    def test_raw_sql_update_blocked(self):
        """Test that raw SQL UPDATE is blocked by trigger."""
        with self.assertRaises(Exception) as cm:
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(
                        "UPDATE core_auditlog SET summary = 'Modified' WHERE id = %s",
                        [self.entry_id],
                    )
        # Check that the error is from the trigger
        self.assertIn("audit log is append-only", str(cm.exception).lower())

    def test_raw_sql_delete_blocked(self):
        """Test that raw SQL DELETE is blocked by trigger."""
        with self.assertRaises(Exception) as cm:
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(
                        "DELETE FROM core_auditlog WHERE id = %s",
                        [self.entry_id],
                    )
        self.assertIn("audit log is append-only", str(cm.exception).lower())

    def test_truncate_allowed(self):
        """Test that TRUNCATE is allowed (for test cleanup)."""
        # This should not raise - TRUNCATE is allowed
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("TRUNCATE TABLE core_auditlog RESTART IDENTITY CASCADE")
        # Verify table is empty
        self.assertEqual(AuditLog.objects.count(), 0)
