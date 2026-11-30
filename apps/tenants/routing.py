"""Tenant resolution from host/path, and tenant-aware URL reversal.

Two addressing modes, same views:
  path: https://{base}/{slug}/...       (ROOT_URLCONF, tenant urls take a tenant_slug kwarg)
  host: https://{slug}.{base}/...       (TENANT_HOST_URLCONF, tenant urls at the root)

The tenant's UUID is the identity; slugs are addresses. Aliases redirect permanently.
"""

from dataclasses import dataclass
from typing import Any, Literal

from django.conf import settings
from django.urls import reverse

from .models import Tenant, TenantSlugAlias
from .validators import SLUG_PATTERN, is_reserved, is_valid_slug_syntax

RoutingMode = Literal["path", "host"]


class TenantSlugConverter:
    regex = SLUG_PATTERN

    def to_python(self, value: str) -> str:
        return value

    def to_url(self, value: str) -> str:
        return value


def _candidate(slug: str) -> bool:
    return is_valid_slug_syntax(slug) and not is_reserved(slug)


def slug_from_host(host: str) -> str | None:
    if not settings.TENANT_HOST_ROUTING_ENABLED:
        return None
    hostname = host.split(":", 1)[0].lower().rstrip(".")
    suffix = "." + settings.PLATFORM_BASE_DOMAIN.lower()
    if not hostname.endswith(suffix):
        return None
    label = hostname[: -len(suffix)]
    if "." in label or not _candidate(label):
        return None
    return label


def slug_from_path(path_info: str) -> str | None:
    first = path_info.lstrip("/").split("/", 1)[0]
    return first if first and _candidate(first) else None


@dataclass(frozen=True)
class SlugLookup:
    tenant: Tenant | None
    is_alias: bool


def lookup_slug(slug: str) -> SlugLookup:
    tenant = Tenant.objects.filter(primary_slug=slug).first()
    if tenant is not None:
        return SlugLookup(tenant, False)
    alias = TenantSlugAlias.objects.select_related("tenant").filter(slug=slug).first()
    if alias is not None:
        return SlugLookup(alias.tenant, True)
    return SlugLookup(None, False)


def tenant_reverse(
    name: str,
    tenant: Tenant,
    mode: RoutingMode = "path",
    args: list[Any] | None = None,
    kwargs: dict[str, Any] | None = None,
) -> str:
    """Reverse a ``tenant:`` URL for ``tenant`` in the given addressing mode."""
    if mode == "host":
        return reverse(name, urlconf=settings.TENANT_HOST_URLCONF, args=args, kwargs=kwargs)
    full_kwargs = {"tenant_slug": tenant.primary_slug, **(kwargs or {})}
    if args:
        raise ValueError("Use kwargs with tenant_reverse in path mode")
    return reverse(name, urlconf=settings.ROOT_URLCONF, kwargs=full_kwargs)


def request_tenant_reverse(request: Any, name: str, **kwargs: Any) -> str:
    return tenant_reverse(name, request.tenant, request.tenant_routing or "path", kwargs=kwargs)
