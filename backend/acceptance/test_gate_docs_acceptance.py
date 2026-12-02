"""Acceptance tests for the API docs (openapi.json) - Gate docs.

Proves that docs/openapi.json is exactly the schema drf-spectacular generates,
and that every /api/v1/ route ends with a slash and requires authentication
except health, login and refresh.
"""

import json
import os
import tempfile

import pytest
from django.conf import settings
from django.core.management import call_command

pytestmark = pytest.mark.acceptance

DOCS_PREFIXES = ("/api/v1/companies/", "/api/v1/products/", "/api/v1/catalog/", "/api/v1/stock/")
NO_AUTH_EXEMPT = {
    "/api/v1/health/",
    "/api/v1/auth/login/",
    "/api/v1/auth/logout/",
    "/api/v1/auth/refresh/",
}


def _load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


# ---------------------------------------------------------------------------
# g_docs_01
# ---------------------------------------------------------------------------


def test_g_docs_01_spectacular_schema_matches_openapi():
    """spectacular validate --fail-on-warn passes and docs/openapi.json equals
    the freshly generated schema (compared as JSON, differing paths printed)."""
    tmp_path = None
    try:
        handle, tmp_path = tempfile.mkstemp(suffix=".json", prefix="generated_schema_")
        os.close(handle)
        call_command(
            "spectacular",
            "--validate",
            "--fail-on-warn",
            "--format",
            "openapi-json",
            "--file",
            tmp_path,
        )
        generated = _load_json(tmp_path)
    finally:
        if tmp_path and os.path.exists(tmp_path):
            os.unlink(tmp_path)

    paths = set(generated.get("paths", {}).keys())
    for prefix in DOCS_PREFIXES:
        found = [p for p in paths if p.startswith(prefix)]
        assert found, f"no generated schema route under {prefix}"

    docs_path = settings.BASE_DIR.parent / "docs" / "openapi.json"
    docs = _load_json(docs_path)
    if docs != generated:
        docs_paths = set(docs.get("paths", {}).keys())
        gen_paths = set(generated.get("paths", {}).keys())
        print("\nPaths only in docs/openapi.json:", sorted(docs_paths - gen_paths))  # noqa: T201
        print("Paths only in generated schema:", sorted(gen_paths - docs_paths))  # noqa: T201
    assert docs == generated, "docs/openapi.json differs from the freshly generated schema"


# ---------------------------------------------------------------------------
# g_docs_02
# ---------------------------------------------------------------------------


def test_g_docs_02_routes_slash_and_auth():
    """Every route under /api/v1/ ends with a slash and requires authentication
    except health, login and refresh."""
    docs_path = settings.BASE_DIR.parent / "docs" / "openapi.json"
    docs = _load_json(docs_path)

    problems = []
    for path, methods in docs.get("paths", {}).items():
        if not path.startswith("/api/v1/"):
            continue
        if not path.endswith("/"):
            problems.append(f"missing trailing slash: {path}")
            continue
        if path in NO_AUTH_EXEMPT:
            continue
        for method, op in methods.items():
            if method == "parameters":
                continue
            if not op.get("security"):
                problems.append(f"{method.upper()} {path} requires no authentication")

    assert not problems, "\n" + "\n".join(sorted(problems))
