import sys

from . import _flags
from .base import *  # noqa: F403
from .base import (
    EMAIL_HOST,
    FIELD_ENCRYPTION_KEYS,
    GOOGLE_DRIVE_MODE,
    GOOGLE_OAUTH_CLIENT_ID,
    GOOGLE_OAUTH_CLIENT_SECRET,
    OTP_PROVIDER,
    OTP_SMS_ENABLED,
    PLATFORM_BASE_DOMAIN,
    SECRET_KEY,
    SOCIAL_LOGIN_MODE,
    env_bool,
    env_int,
)

DEBUG = False

# The image build runs collectstatic with placeholder values; every other entry point
# must refuse unsafe configuration.
_BUILD_STEP = "collectstatic" in sys.argv
if not _BUILD_STEP:
    if len(SECRET_KEY) < 40 or SECRET_KEY.startswith(("change-me", "build-only")):
        raise RuntimeError("DJANGO_SECRET_KEY must be a real secret (40+ chars) in production")
    if OTP_PROVIDER == "mock":
        raise RuntimeError("OTP_PROVIDER=mock is not allowed in production")
    if PAYMENTS_MOCK_ENABLED and not _flags.DEMO:  # noqa: F405
        raise RuntimeError("PAYMENTS_MOCK_ENABLED (the test gateway) is not allowed in production")
    if OTP_SMS_ENABLED:
        raise RuntimeError("OTP_SMS_ENABLED requires an SMS provider, which is not built yet")
    if not FIELD_ENCRYPTION_KEYS:
        raise RuntimeError("FIELD_ENCRYPTION_KEYS is required in production")
    if GOOGLE_DRIVE_MODE == "fake" and not _flags.DEMO:
        raise RuntimeError("GOOGLE_DRIVE_MODE=fake is not allowed in production")
    if GOOGLE_DRIVE_MODE == "live" and not (GOOGLE_OAUTH_CLIENT_ID and GOOGLE_OAUTH_CLIENT_SECRET):
        raise RuntimeError("GOOGLE_DRIVE_MODE=live needs GOOGLE_OAUTH_CLIENT_ID/SECRET")
    if SOCIAL_LOGIN_MODE == "fake":
        raise RuntimeError("SOCIAL_LOGIN_MODE=fake is not allowed in production")
    if EMAIL_HOST in ("mailpit", "localhost") and not _flags.DEMO:
        raise RuntimeError("Configure a real SMTP server (EMAIL_HOST) for production")

SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = env_bool("SECURE_SSL_REDIRECT", True)
SECURE_HSTS_SECONDS = env_int("SECURE_HSTS_SECONDS", 60 * 60 * 24 * 30)
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SESSION_COOKIE_AGE = 60 * 60 * 8
# Tenant subdomains share the login session with the apex domain.
SESSION_COOKIE_DOMAIN = f".{PLATFORM_BASE_DOMAIN}"
CSRF_COOKIE_DOMAIN = f".{PLATFORM_BASE_DOMAIN}"
CSRF_TRUSTED_ORIGINS = [f"https://{PLATFORM_BASE_DOMAIN}", f"https://*.{PLATFORM_BASE_DOMAIN}"]
