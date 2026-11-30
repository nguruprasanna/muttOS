"""URLconf for requests on {slug}.{PLATFORM_BASE_DOMAIN}: the tenant site is at the root."""

from django.urls import include, path

from apps.core import health

urlpatterns = [
    path("healthz/", include(health.urlpatterns)),
    path("accounts/", include("apps.identity.urls")),
    path("", include("apps.tenants.urls")),
]

handler403 = "apps.core.errors.permission_denied"
handler404 = "apps.core.errors.not_found"
