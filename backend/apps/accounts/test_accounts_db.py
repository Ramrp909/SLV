from io import StringIO

import pytest
from django.core.management import call_command
from django.test import TestCase
from testsupport.legacy_core import User

from apps.accounts.models import LoginAttempt

pytestmark = pytest.mark.db


class TestCreateOwnerCommand(TestCase):
    """Tests for create_owner management command."""

    def test_create_owner_success(self):
        """Test creating the first owner user."""
        out = StringIO()
        call_command("create_owner", username="owner", password="SecurePass123!", stdout=out)
        self.assertIn("Owner user created", out.getvalue())

        user = User.objects.get(username="owner")
        self.assertTrue(user.check_password("SecurePass123!"))
        self.assertTrue(user.is_active)

    def test_create_owner_refuses_second_user(self):
        """Test that creating a second user is refused."""
        User.objects.create_user(username="existing", password="SecurePass123!")

        out = StringIO()
        with self.assertRaises(SystemExit) as cm:
            call_command("create_owner", username="owner2", password="SecurePass123!", stdout=out)

        self.assertEqual(cm.exception.code, 1)
        self.assertIn("Owner user already exists", out.getvalue())

    def test_create_owner_applies_password_validators(self):
        """Test that password validators are applied."""
        err = StringIO()
        with self.assertRaises(SystemExit) as cm:
            call_command("create_owner", username="owner", password="weak", stderr=err)

        self.assertEqual(cm.exception.code, 1)
        self.assertIn("password", err.getvalue().lower())


class TestLoginAttemptModel(TestCase):
    """Tests for LoginAttempt model."""

    def test_record_failed_attempt(self):
        """Test recording a failed login attempt."""
        attempt = LoginAttempt.objects.create(
            username="testuser",
            ip_address="127.0.0.1",
            success=False,
        )
        self.assertEqual(attempt.username, "testuser")
        self.assertFalse(attempt.success)

    def test_record_successful_attempt(self):
        """Test recording a successful login attempt."""
        attempt = LoginAttempt.objects.create(
            username="testuser",
            ip_address="127.0.0.1",
            success=True,
        )
        self.assertTrue(attempt.success)
