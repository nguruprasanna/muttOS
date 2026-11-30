"""Tenant-scoped routes. Mounted at /<tenant_slug>/ (path mode) and at / on
{slug}.{base-domain} (host mode). Views get the tenant from request.tenant only."""

from django.urls import path, re_path

from apps.cms.views import serve_tenant_page
from apps.onboarding import views as onboarding_views

from . import views

app_name = "tenant"

urlpatterns = [
    path("manage/", views.manage_dashboard, name="manage"),
    path("manage/submit/", views.submit_for_verification, name="submit"),
    path("manage/publication/", views.set_publication, name="publication"),
    path("manage/languages/", views.add_language, name="languages"),
    path("manage/profile/", onboarding_views.tenant_profile, name="profile"),
    path("manage/documents/", onboarding_views.tenant_documents, name="documents"),
    path("manage/documents/<uuid:document_id>/", onboarding_views.tenant_document, name="document"),
    # Wagtail pages: everything else under the tenant (must stay last).
    path("", serve_tenant_page, name="home"),
    re_path(r"^(?P<path>(?:[\w\-]+/)+)$", serve_tenant_page, name="page"),
]
