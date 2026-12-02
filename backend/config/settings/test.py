"""
Test settings — disables caching so API rate throttling does not interfere
with CI.

Every acceptance test logs in a fresh owner user through
POST /api/v1/auth/login/. With a real cache backend,
LoginRateThrottle accumulates attempts across tests and eventually returns
429 THROTTLED, making CI flaky. DummyCache never stores anything, so each
login starts from zero and tests stay deterministic.

Production (config.settings.prod) is untouched and keeps real caching.
"""

from .base import *  # noqa: F403,F401

DEBUG = False

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.dummy.DummyCache",
    }
}
