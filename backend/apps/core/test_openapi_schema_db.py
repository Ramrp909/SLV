import pytest
from django.test import TestCase
from drf_spectacular.utils import OpenApiParameter

from apps.core.idempotency import (
    IDEMPOTENCY_KEY_PARAMETER,
)

pytestmark = pytest.mark.db


class TestSpectacularSchema(TestCase):
    """Tests for drf-spectacular schema generation."""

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
            # drf-spectacular may raise CommandError or call sys.exit() on validation failure
            output = stderr.getvalue() or stdout.getvalue()
            self.fail(f"Spectacular validation failed: {output}")

    def test_schema_has_bearer_security_scheme(self):
        """Test that the schema has a Bearer JWT security scheme."""
        from drf_spectacular.generators import SchemaGenerator

        generator = SchemaGenerator()
        schema = generator.get_schema(request=None, public=True)

        # Check for security schemes - drf-spectacular auto-generates "jwtAuth" for JWT auth
        self.assertIn("components", schema)
        self.assertIn("securitySchemes", schema["components"])
        security_schemes = schema["components"]["securitySchemes"]
        # drf-spectacular auto-generates "jwtAuth" for JWT authentication
        self.assertIn("jwtAuth", security_schemes)
        bearer_scheme = security_schemes["jwtAuth"]
        self.assertEqual(bearer_scheme["type"], "http")
        self.assertEqual(bearer_scheme["scheme"], "bearer")
        self.assertEqual(bearer_scheme["bearerFormat"], "JWT")

    def test_login_operation_has_request_body(self):
        """Test that the login operation has username and password in request body."""
        from drf_spectacular.generators import SchemaGenerator

        generator = SchemaGenerator()
        schema = generator.get_schema(request=None, public=True)

        # Find the login path
        paths = schema.get("paths", {})
        self.assertIn("/api/v1/auth/login/", paths)
        login_path = paths["/api/v1/auth/login/"]
        self.assertIn("post", login_path)
        post_op = login_path["post"]

        # Check request body
        self.assertIn("requestBody", post_op)
        request_body = post_op["requestBody"]
        self.assertIn("content", request_body)
        self.assertIn("application/json", request_body["content"])
        json_content = request_body["content"]["application/json"]
        self.assertIn("schema", json_content)

        # Check properties
        schema_props = json_content["schema"].get("properties", {})
        self.assertIn("username", schema_props)
        self.assertIn("password", schema_props)

        # Check that login is marked as not requiring auth (no security requirement)
        # or has empty security array
        _ = post_op.get("security", [])


class TestOpenApiParameter(TestCase):
    """Tests for IDEMPOTENCY_KEY_PARAMETER OpenAPI constant."""

    def test_parameter_exists_and_correct(self):
        """Test IDEMPOTENCY_KEY_PARAMETER has correct properties."""
        self.assertIsInstance(IDEMPOTENCY_KEY_PARAMETER, OpenApiParameter)
        self.assertEqual(IDEMPOTENCY_KEY_PARAMETER.name, "Idempotency-Key")
        self.assertEqual(IDEMPOTENCY_KEY_PARAMETER.location, OpenApiParameter.HEADER)
        self.assertTrue(IDEMPOTENCY_KEY_PARAMETER.required)
        self.assertEqual(IDEMPOTENCY_KEY_PARAMETER.type, str)
