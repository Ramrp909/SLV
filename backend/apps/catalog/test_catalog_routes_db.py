import pytest
from django.test import TestCase
from django.urls import resolve, reverse

pytestmark = pytest.mark.db


class TestCompanyRoutesReverseResolve(TestCase):
    """reverse() and resolve() give the same URL paths and names for company routes."""

    def test_company_route_names_and_paths(self):
        cases = [
            ("catalog:company-list", "/api/v1/companies/", None),
            ("catalog:company-detail", "/api/v1/companies/1/", {"pk": 1}),
            ("catalog:company-deactivate", "/api/v1/companies/1/deactivate/", {"pk": 1}),
            ("catalog:company-activate", "/api/v1/companies/1/activate/", {"pk": 1}),
        ]
        for name, expected_path, kwargs in cases:
            with self.subTest(name=name):
                url = reverse(name, kwargs=kwargs or {})
                self.assertEqual(url, expected_path)
                match = resolve(url)
                self.assertEqual(match.url_name, name.split(":")[1])
                self.assertEqual(match.app_name, "catalog")
