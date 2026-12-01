"""Platform URLconf (path-based tenant routing).

Platform routes come first; their first path segments are in RESERVED_SLUGS so a tenant
can never shadow them. Everything else under /<tenant_slug>/ is a tenant site.
"""

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path, re_path, register_converter
from wagtail.admin import urls as wagtailadmin_urls
from wagtail.documents import urls as wagtaildocs_urls

from apps.cms.views import no_global_serve
from apps.core import health
from apps.core.views import home
from apps.payments import public_views as payment_views
from apps.receipts import views as receipt_views
from apps.tenants.routing import TenantSlugConverter

register_converter(TenantSlugConverter, "tenant_slug")

urlpatterns = [
    path("", home, name="home"),
    path("healthz/", include(health.urlpatterns)),
    path("accounts/", include("apps.identity.urls")),
    path(
        "webhooks/payments/<str:provider>/<uuid:account_id>/",
        payment_views.webhook,
        name="payment_webhook",
    ),
    path("r/<uuid:token>/", receipt_views.public_receipt, name="public_receipt"),
    path("r/<uuid:token>/pdf/", receipt_views.public_receipt_pdf, name="public_receipt_pdf"),
    path("", include("apps.onboarding.urls")),
    path("", include("apps.integrations.urls")),
    path("", include("apps.plans.urls")),
    path("", include("apps.studio.urls")),
    path(settings.ADMIN_URL, admin.site.urls),
    path(settings.CMS_ADMIN_PATH, include(wagtailadmin_urls)),
    path("documents/", include(wagtaildocs_urls)),
    path("<tenant_slug:tenant_slug>/", include("apps.tenants.urls")),
    # Named so Wagtail can reverse page URLs; tenant pages are served above.
    re_path(r"^((?:[\w\-]+/)*)$", no_global_serve, name="wagtail_serve"),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

handler403 = "apps.core.errors.permission_denied"
handler404 = "apps.core.errors.not_found"
