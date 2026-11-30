import datetime
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.test import TestCase, TransactionTestCase
from testsupport.legacy_core import User

from apps.core.models import AuditLog
from apps.core.services import AuditService

pytestmark = pytest.mark.db


class TestAuditLogModel(TestCase):
    """Tests for AuditLog model."""

    def setUp(self):
        self.user = User.objects.create_user(username="owner", password="SecurePass123!")

    def test_audit_log_creation(self):
        """Test creating an audit log entry."""
        entry = AuditLog.objects.create(
            action="test.action",
            entity_type="TestModel",
            entity_id="123",
            summary="Test summary",
            before_json={"field": "old"},
            after_json={"field": "new"},
            ip_address="127.0.0.1",
            actor_id=self.user.id,
            actor_username="owner",
        )
        self.assertIsNotNone(entry.id)
        self.assertEqual(entry.action, "test.action")
        self.assertEqual(entry.entity_type, "TestModel")
        self.assertEqual(entry.entity_id, "123")
        self.assertEqual(entry.summary, "Test summary")
        self.assertEqual(entry.before_json, {"field": "old"})
        self.assertEqual(entry.after_json, {"field": "new"})
        self.assertEqual(entry.ip_address, "127.0.0.1")
        self.assertEqual(entry.actor_id, self.user.id)
        self.assertEqual(entry.actor_username, "owner")
        self.assertIsNotNone(entry.timestamp)

    def test_audit_log_nullable_fields(self):
        """Test audit log with nullable fields."""
        entry = AuditLog.objects.create(
            action="test.action",
            entity_type="TestModel",
            entity_id="123",
            summary="Test summary",
            before_json=None,
            after_json=None,
            ip_address=None,
            actor_id=None,
            actor_username=None,
        )
        self.assertIsNone(entry.before_json)
        self.assertIsNone(entry.after_json)
        self.assertIsNone(entry.ip_address)
        self.assertIsNone(entry.actor_id)
        self.assertIsNone(entry.actor_username)

    def test_audit_log_save_raises_on_existing(self):
        """Test that saving an existing audit log entry raises an error."""
        entry = AuditLog.objects.create(
            action="test.action",
            entity_type="TestModel",
            entity_id="123",
            summary="Test summary",
        )
        # Try to save again (should raise)
        entry.summary = "Modified"
        with self.assertRaises(ValidationError):
            entry.save()

    def test_audit_log_delete_raises(self):
        """Test that deleting an audit log entry raises an error."""
        entry = AuditLog.objects.create(
            action="test.action",
            entity_type="TestModel",
            entity_id="123",
            summary="Test summary",
        )
        with self.assertRaises(ValidationError):
            entry.delete()

    def test_audit_log_indexes_exist(self):
        """Test that required indexes exist on the model."""
        indexes = AuditLog._meta.indexes
        index_fields = [tuple(idx.fields) for idx in indexes]
        self.assertIn(("entity_type", "entity_id"), index_fields)
        # timestamp and action indexes are created via db_index=True on the fields
        timestamp_field = AuditLog._meta.get_field("timestamp")
        self.assertTrue(timestamp_field.db_index)
        action_field = AuditLog._meta.get_field("action")
        self.assertTrue(action_field.db_index)


class TestAuditService(TestCase):
    """Tests for AuditService.record."""

    def setUp(self):
        self.user = User.objects.create_user(username="owner", password="SecurePass123!")

    def _make_request(self, ip="127.0.0.1", xff=None):
        """Create a mock request with given IP."""
        request = MagicMock()
        request.META = {"REMOTE_ADDR": ip}
        if xff:
            request.META["HTTP_X_FORWARDED_FOR"] = xff
        return request

    def test_record_basic(self):
        """Test basic audit record creation."""
        request = self._make_request("192.168.1.1")
        AuditService.record(
            action="test.action",
            entity_type="TestModel",
            entity_id="123",
            summary="Test summary",
            before={"field": "old"},
            after={"field": "new"},
            request=request,
            actor=self.user,
        )
        entry = AuditLog.objects.first()
        self.assertIsNotNone(entry)
        self.assertEqual(entry.action, "test.action")
        self.assertEqual(entry.entity_type, "TestModel")
        self.assertEqual(entry.entity_id, "123")
        self.assertEqual(entry.summary, "Test summary")
        self.assertEqual(entry.before_json, {"field": "old"})
        self.assertEqual(entry.after_json, {"field": "new"})
        self.assertEqual(entry.ip_address, "192.168.1.1")
        self.assertEqual(entry.actor_id, self.user.id)
        self.assertEqual(entry.actor_username, "owner")

    def test_record_without_actor(self):
        """Test record without actor."""
        request = self._make_request("10.0.0.1")
        AuditService.record(
            action="test.action",
            entity_type="TestModel",
            entity_id="123",
            summary="Test summary",
            request=request,
            actor=None,
        )
        entry = AuditLog.objects.first()
        self.assertIsNone(entry.actor_id)
        self.assertIsNone(entry.actor_username)

    def test_record_without_request(self):
        """Test record without request."""
        AuditService.record(
            action="test.action",
            entity_type="TestModel",
            entity_id="123",
            summary="Test summary",
            request=None,
            actor=self.user,
        )
        entry = AuditLog.objects.first()
        self.assertEqual(entry.ip_address, "127.0.0.1")  # default

    def test_record_uses_remote_addr_not_xff(self):
        """Test that REMOTE_ADDR is used, X-Forwarded-For is ignored."""
        request = self._make_request("192.168.1.1", xff="10.0.0.1, 172.16.0.1")
        AuditService.record(
            action="test.action",
            entity_type="TestModel",
            entity_id="123",
            summary="Test summary",
            request=request,
            actor=self.user,
        )
        entry = AuditLog.objects.first()
        self.assertEqual(entry.ip_address, "192.168.1.1")

    def test_record_decimal_serialized_as_string(self):
        """Test that Decimal values are serialized as strings."""
        request = self._make_request()
        AuditService.record(
            action="test.action",
            entity_type="TestModel",
            entity_id="123",
            summary="Test summary",
            before={"price": Decimal("123.45"), "nested": {"cost": Decimal("10.00")}},
            after={"price": Decimal("150.00")},
            request=request,
            actor=self.user,
        )
        entry = AuditLog.objects.first()
        self.assertEqual(entry.before_json["price"], "123.45")
        self.assertEqual(entry.before_json["nested"]["cost"], "10.00")
        self.assertEqual(entry.after_json["price"], "150.00")

    def test_record_date_serialized_as_string(self):
        """Test that date/datetime values are serialized as ISO strings."""
        request = self._make_request()
        test_date = datetime.date(2026, 11, 5)
        test_datetime = datetime.datetime(2026, 11, 5, 14, 30, 45, tzinfo=datetime.UTC)
        AuditService.record(
            action="test.action",
            entity_type="TestModel",
            entity_id="123",
            summary="Test summary",
            before={"created": test_date, "updated": test_datetime},
            after={},
            request=request,
            actor=self.user,
        )
        entry = AuditLog.objects.first()
        self.assertEqual(entry.before_json["created"], "2026-11-05")
        self.assertEqual(entry.before_json["updated"], "2026-11-05T14:30:45+00:00")

    def test_record_uuid_serialized_as_string(self):
        """Test that UUID values are serialized as strings."""
        import uuid

        request = self._make_request()
        test_uuid = uuid.uuid4()
        AuditService.record(
            action="test.action",
            entity_type="TestModel",
            entity_id="123",
            summary="Test summary",
            before={"id": test_uuid},
            after={},
            request=request,
            actor=self.user,
        )
        entry = AuditLog.objects.first()
        self.assertEqual(entry.before_json["id"], str(test_uuid))

    def test_record_redacts_password_fields(self):
        """Test that password fields are redacted."""
        request = self._make_request()
        AuditService.record(
            action="test.action",
            entity_type="TestModel",
            entity_id="123",
            summary="Test summary",
            before={
                "password": "secret123",
                "old_password": "oldsecret",
                "new_password": "newsecret",
                "token": "abc123",
                "access": "access_token",
                "refresh": "refresh_token",
                "secret": "mysecret",
                "authorization": "Bearer xyz",
            },
            after={},
            request=request,
            actor=self.user,
        )
        entry = AuditLog.objects.first()
        for key in [
            "password",
            "old_password",
            "new_password",
            "token",
            "access",
            "refresh",
            "secret",
            "authorization",
        ]:
            self.assertEqual(entry.before_json[key.lower()], "[REDACTED]")

    def test_record_redacts_case_insensitive(self):
        """Test that redaction is case-insensitive."""
        request = self._make_request()
        AuditService.record(
            action="test.action",
            entity_type="TestModel",
            entity_id="123",
            summary="Test summary",
            before={
                "PASSWORD": "secret",
                "Old_Password": "old",
                "New-Password": "new",
                "TOKEN": "token",
                "ACCESS": "access",
                "REFRESH": "refresh",
                "SECRET": "secret",
                "AUTHORIZATION": "auth",
            },
            after={},
            request=request,
            actor=self.user,
        )
        entry = AuditLog.objects.first()
        for key in entry.before_json:
            self.assertEqual(entry.before_json[key], "[REDACTED]")

    def test_record_redacts_nested(self):
        """Test that redaction works in nested dicts."""
        request = self._make_request()
        AuditService.record(
            action="test.action",
            entity_type="TestModel",
            entity_id="123",
            summary="Test summary",
            before={
                "user": {
                    "password": "secret",
                    "profile": {"token": "nested_token"},
                }
            },
            after={},
            request=request,
            actor=self.user,
        )
        entry = AuditLog.objects.first()
        self.assertEqual(entry.before_json["user"]["password"], "[REDACTED]")
        self.assertEqual(entry.before_json["user"]["profile"]["token"], "[REDACTED]")

    def test_record_redacts_in_lists(self):
        """Test that redaction works inside lists of dicts."""
        request = self._make_request()
        AuditService.record(
            action="test.action",
            entity_type="TestModel",
            entity_id="123",
            summary="Test summary",
            before={
                "users": [{"password": "pass1"}, {"password": "pass2"}],
                "tokens": [{"token": "token1"}, {"token": "token2"}],
            },
            after={},
            request=request,
            actor=self.user,
        )
        entry = AuditLog.objects.first()
        self.assertEqual(entry.before_json["users"][0]["password"], "[REDACTED]")
        self.assertEqual(entry.before_json["users"][1]["password"], "[REDACTED]")
        self.assertEqual(entry.before_json["tokens"][0]["token"], "[REDACTED]")
        self.assertEqual(entry.before_json["tokens"][1]["token"], "[REDACTED]")

    def test_record_summary_truncated_to_500(self):
        """Test that summary is truncated to 500 characters."""
        request = self._make_request()
        long_summary = "x" * 600
        AuditService.record(
            action="test.action",
            entity_type="TestModel",
            entity_id="123",
            summary=long_summary,
            request=request,
            actor=self.user,
        )
        entry = AuditLog.objects.first()
        self.assertEqual(len(entry.summary), 500)

    def test_record_actor_username_truncated_to_150(self):
        """Test that actor_username is truncated to 150 characters."""
        request = self._make_request()
        # Create a mock actor with long username
        from unittest.mock import MagicMock

        long_username = "u" * 200
        actor = MagicMock()
        actor.id = 999
        actor.username = long_username
        AuditService.record(
            action="test.action",
            entity_type="TestModel",
            entity_id="123",
            summary="Test",
            request=request,
            actor=actor,
        )
        entry = AuditLog.objects.first()
        self.assertEqual(len(entry.actor_username), 150)
        self.assertEqual(entry.actor_username, "u" * 150)

    def test_record_in_transaction_rolls_back(self):
        """Test that audit entry rolls back with failed transaction."""
        request = self._make_request()
        try:
            with transaction.atomic():
                AuditService.record(
                    action="test.action",
                    entity_type="TestModel",
                    entity_id="123",
                    summary="Test summary",
                    request=request,
                    actor=self.user,
                )
                raise Exception("Force rollback")
        except Exception:
            pass
        self.assertEqual(AuditLog.objects.count(), 0)


class TestSpectacularAuditLog(TestCase):
    """Tests for drf-spectacular schema for audit log endpoint."""

    def test_spectacular_validate_passes(self):
        """Test that spectacular --validate --fail-on-warn succeeds."""
        import io

        from django.core.management import call_command
        from django.core.management.base import CommandError

        stdout = io.StringIO()
        stderr = io.StringIO()
        try:
            call_command(
                "spectacular", "--validate", "--fail-on-warn", stdout=stdout, stderr=stderr
            )
        except (CommandError, SystemExit):
            output = stderr.getvalue() or stdout.getvalue()
            self.fail(f"Spectacular validation failed: {output}")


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
