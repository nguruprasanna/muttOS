import re

from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

# 3–63 chars, lowercase letters/digits/hyphens, no leading/trailing hyphen. Also a valid
# DNS label, so every path slug can later become {slug}.{base-domain} unchanged.
SLUG_PATTERN = r"[a-z0-9](?:[a-z0-9-]{1,61}[a-z0-9])"
_SLUG_RE = re.compile(rf"^{SLUG_PATTERN}$")

# First path segments / subdomains the platform keeps for itself. Extend before adding
# any new top-level route. Never shrink: an existing tenant could then shadow a route.
RESERVED_SLUGS = frozenset(
    {
        "about",
        "accounts",
        "admin",
        "api",
        "app",
        "assets",
        "auth",
        "blog",
        "cdn",
        "cms",
        "documents",
        "images",
        "contact",
        "dashboard",
        "docs",
        "field",
        "healthz",
        "help",
        "integrations",
        "internal",
        "login",
        "logout",
        "mail",
        "manage",
        "media",
        "muttos",
        "platform",
        "platform-admin",
        "privacy",
        "register",
        "root",
        "search",
        "signup",
        "smtp",
        "srirayaru",
        "static",
        "status",
        "studio",
        "support",
        "system",
        "terms",
        "webhooks",
        "www",
    }
)


def is_reserved(value: str) -> bool:
    from django.conf import settings

    admin_segment = settings.ADMIN_URL.strip("/").split("/", 1)[0]
    return value in RESERVED_SLUGS or value == admin_segment


def is_valid_slug_syntax(value: str) -> bool:
    return bool(_SLUG_RE.match(value)) and "--" not in value


def validate_tenant_slug(value: str) -> None:
    if not is_valid_slug_syntax(value):
        raise ValidationError(
            _("Use 3–63 lowercase letters, numbers or single hyphens (for example: saligrama)."),
            code="invalid_slug",
        )
    if is_reserved(value):
        raise ValidationError(
            _("This web address is reserved. Please choose another."), code="reserved_slug"
        )


def validate_language(value: str) -> None:
    from django.conf import settings

    if value not in {code for code, _name in settings.LANGUAGES}:
        raise ValidationError(_("This language is not supported."), code="invalid_language")
