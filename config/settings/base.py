"""Settings shared by every environment. Environment-specific modules import * from here."""

from pathlib import Path

from celery.schedules import crontab

from apps.core.env import env, env_bool, env_int, env_list

BASE_DIR = Path(__file__).resolve().parents[2]

SECRET_KEY = env("DJANGO_SECRET_KEY")
DEBUG = env_bool("DJANGO_DEBUG", False)
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1,.localhost")

# --- Platform / routing -------------------------------------------------------
PLATFORM_NAME = env("PLATFORM_NAME", "Sri Rayaru Mutt Network")
# Tenants live at https://{PLATFORM_BASE_DOMAIN}/{slug}/ and, when host routing is
# enabled, at https://{slug}.{PLATFORM_BASE_DOMAIN}/. Never hard-code the production domain.
PLATFORM_BASE_DOMAIN = env("PLATFORM_BASE_DOMAIN", "localhost")
TENANT_HOST_ROUTING_ENABLED = env_bool("TENANT_HOST_ROUTING_ENABLED", True)
ADMIN_URL = env("DJANGO_ADMIN_URL", "platform-admin/")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.postgres",
    # Wagtail: public website content only. Money, bookings, complaints and permissions
    # live in explicit Django models (see docs/adr/0001).
    "wagtail.contrib.simple_translation",
    "wagtail.locales",
    "wagtail.sites",
    "wagtail.users",
    "wagtail.snippets",
    "wagtail.documents",
    "wagtail.images",
    "wagtail.search",
    "wagtail.admin",
    "wagtail",
    "modelcluster",
    "taggit",
    "apps.core",
    "apps.identity",
    "apps.tenants",
    "apps.audit",
    "apps.cms",
    "apps.onboarding",
    "apps.integrations",
    "apps.documents",
    "apps.plans",
    "apps.studio",
    "apps.devotees",
    "apps.calendars",
    "apps.sevas",
    "apps.campaigns",
    "apps.donations",
    "apps.receipts",
    "apps.payments",
    "apps.reservations",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "apps.core.middleware.RequestContextMiddleware",
    "apps.core.middleware.SecurityHeadersMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "apps.cms.admin_guard.CmsAdminGuardMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "apps.tenants.middleware.TenantMiddleware",
]

ROOT_URLCONF = "config.urls"
TENANT_HOST_URLCONF = "config.urls_host"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "apps.core.context_processors.platform",
            ],
        },
    },
]

# --- Database -----------------------------------------------------------------
# Runtime processes connect as the restricted app role. Migrations run as the owner role
# (see docker-compose `manage` service). Every request is atomic; tenant requests also
# carry a transaction-local `app.current_tenant` used by Row-Level Security policies.
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": env("DB_NAME", "muttos"),
        "USER": env("DB_USER"),
        "PASSWORD": env("DB_PASSWORD"),
        "HOST": env("DB_HOST", "postgres"),
        "PORT": env("DB_PORT", "5432"),
        "ATOMIC_REQUESTS": True,
        "CONN_MAX_AGE": env_int("DB_CONN_MAX_AGE", 60),
        "CONN_HEALTH_CHECKS": True,
        "OPTIONS": {"application_name": "muttos"},
    }
}
# Name of the restricted runtime role. post_migrate grants DML on tables to it.
DB_APP_ROLE = env("DB_APP_ROLE", "muttos_app")

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
AUTH_USER_MODEL = "identity.User"

# --- Cache / Celery -----------------------------------------------------------
REDIS_URL = env("REDIS_URL", "redis://redis:6379/0")
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": REDIS_URL,
    }
}

CELERY_BROKER_URL = REDIS_URL
CELERY_RESULT_BACKEND = None
CELERY_TASK_ACKS_LATE = True
CELERY_TASK_REJECT_ON_WORKER_LOST = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_TASK_TIME_LIMIT = 300
CELERY_TASK_SOFT_TIME_LIMIT = 240
CELERY_BEAT_SCHEDULE = {
    "worker-heartbeat": {"task": "core.heartbeat", "schedule": 60.0},
    "drive-health": {"task": "integrations.check_all_drive_connections", "schedule": 6 * 3600.0},
    "seva-expire-unpaid": {"task": "sevas.expire_unpaid", "schedule": 3600.0},
    "payments-expire-holds": {"task": "payments.expire_holds", "schedule": 300.0},
    "reservations-expire-holds": {"task": "reservations.expire_holds", "schedule": 300.0},
    "payments-reconcile": {
        "task": "payments.reconcile_all",
        "schedule": crontab(hour=2, minute=30),  # nightly, after gateway payout reports
    },
}
WORKER_HEARTBEAT_MAX_AGE_SECONDS = 300

# --- Payments (each mutt is paid directly; see docs/payments.md) ---------------
# How long a website booking holds its place while the devotee pays online.
PAYMENT_HOLD_MINUTES = env_int("PAYMENT_HOLD_MINUTES", 30)
# Donation orders (no place to hold) stay payable this long.
PAYMENT_DONATION_ORDER_HOURS = 24
# The built-in test gateway: never in production.
PAYMENTS_MOCK_ENABLED = env_bool("PAYMENTS_MOCK_ENABLED", DEBUG)
# Gateway API timeouts (seconds) and the largest webhook body accepted.
PAYMENT_HTTP_TIMEOUT = 15.0
PAYMENT_WEBHOOK_MAX_BYTES = 256 * 1024
# A captured gateway payment not paid out to the bank after this many days → exception.
PAYMENT_SETTLEMENT_GRACE_DAYS = 5

# --- Auth / sessions ----------------------------------------------------------
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 12},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
LOGIN_URL = "identity:login"
LOGIN_REDIRECT_URL = "home"
SESSION_COOKIE_AGE = 60 * 60 * 12
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
# Sensitive actions require authentication within this window (see identity.decorators).
RECENT_AUTH_MAX_AGE_SECONDS = 15 * 60

# "mock" (code printed to the log) or "email" (sent via the email settings below).
OTP_PROVIDER = env("OTP_PROVIDER", "mock")
# SMS needs TRAI DLT registration + an SMS provider; off until both exist.
OTP_SMS_ENABLED = env_bool("OTP_SMS_ENABLED", False)
OTP_CODE_TTL_SECONDS = 10 * 60
OTP_MAX_ATTEMPTS = 5
OTP_MAX_REQUESTS_PER_HOUR = 5
OTP_RESEND_COOLDOWN_SECONDS = 30
OTP_MAX_REQUESTS_PER_IP_PER_HOUR = 30

# --- Email (SMTP) --------------------------------------------------------------
# Locally: Mailpit (docker compose) catches everything at http://localhost:8025.
EMAIL_BACKEND = env("EMAIL_BACKEND", "django.core.mail.backends.smtp.EmailBackend")
EMAIL_HOST = env("EMAIL_HOST", "mailpit")
EMAIL_PORT = env_int("EMAIL_PORT", 1025)
EMAIL_HOST_USER = env("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS", False)  # STARTTLS, usually port 587
EMAIL_USE_SSL = env_bool("EMAIL_USE_SSL", False)  # implicit TLS, usually port 465
EMAIL_TIMEOUT = env_int("EMAIL_TIMEOUT", 10)
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", "Sri Rayaru Mutt Network <no-reply@localhost>")
SERVER_EMAIL = DEFAULT_FROM_EMAIL

# --- Security headers ---------------------------------------------------------
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"
X_FRAME_OPTIONS = "DENY"
# The Wagtail admin needs inline scripts/styles and same-origin framing (live preview).
# This relaxed policy applies ONLY under /cms/; public pages keep the strict policy.
CONTENT_SECURITY_POLICY_ADMIN = (
    "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
    "script-src 'self' 'unsafe-inline'; font-src 'self' data:; connect-src 'self'; "
    "frame-src 'self'; frame-ancestors 'self'; base-uri 'self'; form-action 'self'; "
    "object-src 'none'"
)
# Public media may live on a bucket/CDN origin in production (PUBLIC_MEDIA_ORIGIN).
PUBLIC_MEDIA_ORIGIN = env("PUBLIC_MEDIA_ORIGIN", "")
# YouTube: thumbnails from i.ytimg.com; the player (privacy-enhanced mode) is framed only
# after a visitor clicks play.
CONTENT_SECURITY_POLICY = (
    f"default-src 'self'; img-src 'self' data: https://i.ytimg.com {PUBLIC_MEDIA_ORIGIN}; "
    f"media-src 'self' {PUBLIC_MEDIA_ORIGIN}; style-src 'self'; script-src 'self'; "
    "font-src 'self'; connect-src 'self'; "
    "frame-src 'self' https://www.youtube-nocookie.com; "
    "frame-ancestors 'none'; base-uri 'self'; form-action 'self'; object-src 'none'"
)
DATA_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024
GALLERY_MAX_VIDEOS = 24

# --- I18N ---------------------------------------------------------------------
LANGUAGE_CODE = "en"
# Launch languages. Adding one later: append here, then run `make seed` or
# provision_tenant_cms (creates the Wagtail locale). Removing one: see cms provisioning.
LANGUAGES = [
    ("en", "English"),
    ("kn", "ಕನ್ನಡ"),
    ("ta", "தமிழ்"),
    ("te", "తెలుగు"),
]
TIME_ZONE = "Asia/Kolkata"
USE_I18N = True
USE_TZ = True

# --- Static -------------------------------------------------------------------
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]

# Public media (Wagtail images/documents). Phase C moves this behind StorageBackend
# (Google Drive / S3). Private uploads (verification evidence) are stored separately
# and only ever served through an authorizing view.
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"
PRIVATE_MEDIA_ROOT = BASE_DIR / "private_media"
PRIVATE_UPLOAD_MAX_BYTES = 10 * 1024 * 1024
# Absolute ceiling for any single upload, whatever the plan says. Files are currently
# processed in memory; raise only together with streaming uploads (see docs/storage).
UPLOAD_HARD_LIMIT_BYTES = 250 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024  # bigger uploads spool to a temp file
MALWARE_SCANNER = env("MALWARE_SCANNER", "noop")

# --- Secrets at rest ------------------------------------------------------------------
# Comma-separated Fernet keys, newest first (rotation). `make bootstrap` generates one.
FIELD_ENCRYPTION_KEYS = env("FIELD_ENCRYPTION_KEYS", "")

# --- AI Website Studio -----------------------------------------------------------------
# "starter" (offline drafts, no API calls) or "claude" (needs ANTHROPIC_API_KEY or an
# `ant auth login` profile). Only public website facts are ever sent to the AI.
STUDIO_AI_ENGINE = env("STUDIO_AI_ENGINE", "starter")
STUDIO_AI_MODEL = env("STUDIO_AI_MODEL", "claude-opus-5-5")
STUDIO_AI_EFFORT = env("STUDIO_AI_EFFORT", "medium")
# API keys from the Anthropic Console (console.anthropic.com). Use one workspace/key for
# the platform team and another for mutts, each with its own spend limit.
ANTHROPIC_API_KEY = env("ANTHROPIC_API_KEY", "")
STUDIO_AI_TEAM_API_KEY = env("STUDIO_AI_TEAM_API_KEY", "")
STUDIO_AI_MUTT_API_KEY = env("STUDIO_AI_MUTT_API_KEY", "")
# Sign in with Google / Microsoft: "fake" (local simulation), "live" or "disabled".
SOCIAL_LOGIN_MODE = env("SOCIAL_LOGIN_MODE", "fake")
GOOGLE_LOGIN_CLIENT_ID = env(
    "GOOGLE_LOGIN_CLIENT_ID", env("GOOGLE_OAUTH_CLIENT_ID", "fake-client-id")
)
GOOGLE_LOGIN_CLIENT_SECRET = env(
    "GOOGLE_LOGIN_CLIENT_SECRET", env("GOOGLE_OAUTH_CLIENT_SECRET", "")
)
MICROSOFT_LOGIN_CLIENT_ID = env("MICROSOFT_LOGIN_CLIENT_ID", "fake-microsoft-client-id")
MICROSOFT_LOGIN_CLIENT_SECRET = env("MICROSOFT_LOGIN_CLIENT_SECRET", "")
# Mutt self-registration (/register/) – off until the platform rolls it out.
SELF_REGISTRATION_ENABLED = env_bool("SELF_REGISTRATION_ENABLED", False)
PLATFORM_CONTACT_EMAIL = env("PLATFORM_CONTACT_EMAIL", "team@example.test")

# --- Platform storage ------------------------------------------------------------------
# "local" (disk, dev) or "s3" (any S3-compatible object store, production).
PLATFORM_STORAGE = env("PLATFORM_STORAGE", "local")
S3_ENDPOINT_URL = env("S3_ENDPOINT_URL", "")  # empty = AWS; set for MinIO/R2/Wasabi etc.
S3_REGION = env("S3_REGION", "ap-south-1")
S3_ACCESS_KEY_ID = env("S3_ACCESS_KEY_ID", "")
S3_SECRET_ACCESS_KEY = env("S3_SECRET_ACCESS_KEY", "")
S3_MEDIA_BUCKET = env("S3_MEDIA_BUCKET", "")  # public website media
S3_PRIVATE_BUCKET = env("S3_PRIVATE_BUCKET", "")  # evidence + tenant files (never public)

# --- Google Drive (tenant-owned storage) ----------------------------------------------
# "disabled", "fake" (local simulation, no Google account needed) or "live".
GOOGLE_DRIVE_MODE = env("GOOGLE_DRIVE_MODE", "fake")
GOOGLE_OAUTH_CLIENT_ID = env("GOOGLE_OAUTH_CLIENT_ID", "")
GOOGLE_OAUTH_CLIENT_SECRET = env("GOOGLE_OAUTH_CLIENT_SECRET", "")
GOOGLE_OAUTH_REDIRECT_URI = env(
    "GOOGLE_OAUTH_REDIRECT_URI",
    f"{env('PLATFORM_PUBLIC_URL', 'http://localhost:8000')}/integrations/google/oauth/callback/",
)
# Narrowest useful scope: the app only sees files it created (no access to the rest of
# the mutt's Drive). openid+email only to show WHICH Google account is connected.
GOOGLE_OAUTH_SCOPES = ["https://www.googleapis.com/auth/drive.file", "openid", "email"]
GOOGLE_DRIVE_FAKE_ROOT = BASE_DIR / "private_media" / "fake-google-drive"

_S3_OPTIONS = {
    "endpoint_url": S3_ENDPOINT_URL or None,
    "region_name": S3_REGION,
    "access_key": S3_ACCESS_KEY_ID or None,
    "secret_key": S3_SECRET_ACCESS_KEY or None,
    "file_overwrite": False,
    "default_acl": None,
}
if PLATFORM_STORAGE == "s3":
    # Public website media (Wagtail images/documents). Served via the bucket/CDN.
    STORAGES = {
        "default": {
            "BACKEND": "storages.backends.s3.S3Storage",
            "OPTIONS": {**_S3_OPTIONS, "bucket_name": S3_MEDIA_BUCKET, "querystring_auth": False},
        },
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }

# --- Wagtail ------------------------------------------------------------------
WAGTAIL_SITE_NAME = PLATFORM_NAME
PLATFORM_PUBLIC_URL = env("PLATFORM_PUBLIC_URL", "http://localhost:8000")
WAGTAILADMIN_BASE_URL = PLATFORM_PUBLIC_URL
CMS_ADMIN_PATH = "cms/"
# Staff sign in with OTP like everyone else; Wagtail never handles passwords.
WAGTAILADMIN_LOGIN_URL = "/accounts/login/"
WAGTAIL_PASSWORD_MANAGEMENT_ENABLED = False
WAGTAIL_PASSWORD_RESET_ENABLED = False
WAGTAILUSERS_PASSWORD_ENABLED = False
# The email address is the login identity; it must not change without OTP proof.
WAGTAIL_EMAIL_MANAGEMENT_ENABLED = False
WAGTAIL_GRAVATAR_PROVIDER_URL = None
WAGTAIL_ENABLE_UPDATE_CHECK = False
WAGTAIL_ENABLE_WHATS_NEW_BANNER = False
WAGTAIL_I18N_ENABLED = True
WAGTAIL_CONTENT_LANGUAGES = LANGUAGES
WAGTAILSEARCH_BACKENDS = {"default": {"BACKEND": "wagtail.search.backends.database"}}
WAGTAILIMAGES_MAX_UPLOAD_SIZE = 10 * 1024 * 1024
WAGTAILIMAGES_MAX_IMAGE_PIXELS = 64_000_000
WAGTAILIMAGES_EXTENSIONS = ["jpg", "jpeg", "png", "webp"]
# Documents include videos (MP4/WebM) for the website's video block.
WAGTAILDOCS_EXTENSIONS = ["pdf", "mp4", "webm"]
WAGTAILIMAGES_IMAGE_FORM_BASE = "apps.cms.forms.TenantImageForm"
WAGTAILDOCS_DOCUMENT_FORM_BASE = "apps.cms.forms.TenantDocumentForm"
WAGTAILDOCS_SERVE_METHOD = "serve_view"
WAGTAILIMAGES_IMAGE_MODEL = "cms.TenantImage"
WAGTAILDOCS_DOCUMENT_MODEL = "cms.TenantDocument"
# Path (srirayaru.com/{slug}/) or host ({slug}.srirayaru.com) for canonical page URLs
# generated outside a request (emails, sitemaps).
TENANT_CANONICAL_ROUTING = env("TENANT_CANONICAL_ROUTING", "path")

# --- Logging ------------------------------------------------------------------
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {"context": {"()": "apps.core.logging.ContextFilter"}},
    "formatters": {"json": {"()": "apps.core.logging.JsonFormatter"}},
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "json", "filters": ["context"]},
    },
    "root": {"handlers": ["console"], "level": env("LOG_LEVEL", "INFO")},
    "loggers": {
        "django.db.backends": {"level": "WARNING"},
        "django_tasks": {"level": "WARNING"},
        "wagtail": {"level": "WARNING"},
    },
}
