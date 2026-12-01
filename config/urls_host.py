"""URLconf for requests on {slug}.{PLATFORM_BASE_DOMAIN}: the tenant site is at the root."""

from django.conf import settings
from django.urls import include, path, re_path
from wagtail.admin import urls as wagtailadmin_urls
from wagtail.documents import urls as wagtaildocs_urls

from apps.cms.views import no_global_serve
from apps.core import health
from apps.payments import public_views as payment_views
from apps.receipts import views as receipt_views

urlpatterns = [
    path("healthz/", include(health.urlpatterns)),
    path("accounts/", include("apps.identity.urls")),
    path(
        "webhooks/payments/<str:provider>/<uuid:account_id>/",
        payment_views.webhook,
        name="payment_webhook",
    ),
    path("r/<uuid:token>/", receipt_views.public_receipt, name="public_receipt"),
    path("r/<uuid:token>/pdf/", receipt_views.public_receipt_pdf, name="public_receipt_pdf"),
    path(settings.CMS_ADMIN_PATH, include(wagtailadmin_urls)),
    path("documents/", include(wagtaildocs_urls)),
    path("", include("apps.tenants.urls")),
    re_path(r"^((?:[\w\-]+/)*)$", no_global_serve, name="wagtail_serve"),
]

if settings.DEBUG:  # production serves media from the bucket/CDN or the web server
    from django.conf.urls.static import static

    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

handler403 = "apps.core.errors.permission_denied"
handler404 = "apps.core.errors.not_found"
