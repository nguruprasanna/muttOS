"""Tenant-scoped routes. Mounted at /<tenant_slug>/ (path mode) and at / on
{slug}.{base-domain} (host mode). Views get the tenant from request.tenant only."""

from django.urls import path, re_path

from apps.cms.media_views import design_page, design_preview, media_page, news_page
from apps.cms.views import serve_tenant_page
from apps.documents import views as document_views
from apps.integrations import views as integration_views
from apps.onboarding import views as onboarding_views

from . import views

app_name = "tenant"

urlpatterns = [
    path("manage/", views.manage_dashboard, name="manage"),
    path("login/", views.mutt_login, name="login"),
    path("manage/media/", media_page, name="media"),
    path("manage/news/", news_page, name="news"),
    path("manage/design/", design_page, name="design"),
    path("manage/design/preview/", design_preview, name="design_preview"),
    path("manage/submit/", views.submit_for_verification, name="submit"),
    path("manage/publication/", views.set_publication, name="publication"),
    path("manage/languages/", views.add_language, name="languages"),
    path("manage/profile/", onboarding_views.tenant_profile, name="profile"),
    path("manage/documents/", onboarding_views.tenant_documents, name="documents"),
    path("manage/documents/<uuid:document_id>/", onboarding_views.tenant_document, name="document"),
    path("manage/files/", document_views.files_page, name="files"),
    path("manage/files/storage/", document_views.storage_target, name="storage_target"),
    path(
        "manage/files/<uuid:file_id>/download/", document_views.file_download, name="file_download"
    ),
    path("manage/files/<uuid:file_id>/delete/", document_views.file_delete, name="file_delete"),
    path("manage/files/<uuid:file_id>/move/", document_views.file_move, name="file_move"),
    path("manage/integrations/", integration_views.integrations_page, name="integrations"),
    path(
        "manage/integrations/google/connect/",
        integration_views.connect_google,
        name="google_connect",
    ),
    path(
        "manage/integrations/google/disconnect/",
        integration_views.disconnect_google,
        name="google_disconnect",
    ),
    path("manage/integrations/google/check/", integration_views.check_google, name="google_check"),
    # Wagtail pages: everything else under the tenant (must stay last).
    path("", serve_tenant_page, name="home"),
    re_path(r"^(?P<path>(?:[\w\-]+/)+)$", serve_tenant_page, name="page"),
]
