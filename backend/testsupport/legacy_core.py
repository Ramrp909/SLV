"""Test-support helpers shared by re-organised apps/core test files.
Moved byte-identical from legacy apps/core/tests.py.
testsupport must never be imported by production code (apps/, config/, common/).
"""

from django.contrib.auth import get_user_model

User = get_user_model()
