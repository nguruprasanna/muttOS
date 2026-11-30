from typing import Any

from django.conf import settings
from django.http import HttpRequest
from django.urls import reverse


def platform_url(request: HttpRequest, name: str, **kwargs: Any) -> str:
    """Reverse a platform (non-tenant) route. On a tenant subdomain the platform routes
    live on the apex domain, so an absolute URL is returned there."""
    path = reverse(name, urlconf=settings.ROOT_URLCONF, kwargs=kwargs or None)
    if getattr(request, "tenant_routing", None) == "host":
        host = request.get_host()
        port = ":" + host.rsplit(":", 1)[1] if ":" in host else ""
        return f"{request.scheme}://{settings.PLATFORM_BASE_DOMAIN}{port}{path}"
    return path


def platform_hosts(request: HttpRequest) -> set[str]:
    """Hosts a post-login redirect may target: this host and the apex domain."""
    host = request.get_host()
    port = ":" + host.rsplit(":", 1)[1] if ":" in host else ""
    return {host, settings.PLATFORM_BASE_DOMAIN + port}
