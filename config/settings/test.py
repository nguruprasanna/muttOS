import os

# Tests run as the OWNER role (it must create the test database and run migrations).
# tests/conftest.py then switches every DB test to the restricted app role with
# `SET LOCAL ROLE`, so Row-Level Security is exercised exactly as in production.
os.environ.setdefault("DJANGO_SECRET_KEY", "test-only-secret-key-not-for-production")

from .base import *  # noqa: F403
from .base import DATABASES

DEBUG = False
DATABASES["default"]["CONN_MAX_AGE"] = 0
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
CELERY_TASK_ALWAYS_EAGER = True
CELERY_TASK_EAGER_PROPAGATES = True
OTP_PROVIDER = "mock"
OTP_SMS_ENABLED = False
EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
DEFAULT_FROM_EMAIL = "Test Platform <no-reply@example.test>"
PLATFORM_BASE_DOMAIN = "testserver.local"
ALLOWED_HOSTS = ["testserver", ".testserver.local", "testserver.local"]
LOGGING = {"version": 1, "disable_existing_loggers": False}
FIELD_ENCRYPTION_KEYS = "uS9n3Zq2E5m0pQ8a7b6c5d4e3f2g1h0i9j8k7l6m5n4="
GOOGLE_DRIVE_MODE = "fake"
GOOGLE_OAUTH_CLIENT_ID = "test-client-id"
GOOGLE_OAUTH_CLIENT_SECRET = "test-client-secret"
PLATFORM_STORAGE = "local"
SELF_REGISTRATION_ENABLED = True  # flows under test; the off-state has its own test
STUDIO_AI_ENGINE = "starter"
SOCIAL_LOGIN_MODE = "fake"
PAYMENTS_MOCK_ENABLED = True
