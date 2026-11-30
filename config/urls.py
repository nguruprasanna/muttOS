"""Platform URLconf (path-based tenant routing).

Platform routes come first; their first path segments are in RESERVED_SLUGS so a tenant
can never shadow them. Everything else under /<tenant_slug>/ is a tenant site.
"""

from django.conf import settings
from django.contrib import admin
from django.urls import include, path, register_converter

from apps.core import health
from apps.core.views import home
from apps.tenants.routing import TenantSlugConverter

register_converter(TenantSlugConverter, "tenant_slug")

urlpatterns = [
    path("", home, name="home"),
    path("healthz/", include(health.urlpatterns)),
    path("accounts/", include("apps.identity.urls")),
    path(settings.ADMIN_URL, admin.site.urls),
    path("<tenant_slug:tenant_slug>/", include("apps.tenants.urls")),
]

handler403 = "apps.core.errors.permission_denied"
handler404 = "apps.core.errors.not_found"
