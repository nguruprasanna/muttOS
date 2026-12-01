"""Tenant-scoped routes. Mounted at /<tenant_slug>/ (path mode) and at / on
{slug}.{base-domain} (host mode). Views get the tenant from request.tenant only."""

from django.urls import path, re_path

from apps.cms.media_views import design_page, design_preview, media_page, news_page
from apps.cms.views import serve_tenant_page
from apps.documents import views as document_views
from apps.donations import views as donation_views
from apps.integrations import views as integration_views
from apps.onboarding import views as onboarding_views
from apps.receipts import reports as report_views
from apps.receipts import views as receipt_views
from apps.sevas import public_views as seva_public
from apps.sevas import staff_views as seva_staff

from . import views

app_name = "tenant"

urlpatterns = [
    path("manage/", views.manage_dashboard, name="manage"),
    path("login/", views.mutt_login, name="login"),
    path("manage/media/", media_page, name="media"),
    path("manage/news/", news_page, name="news"),
    path("manage/design/", design_page, name="design"),
    path("manage/design/preview/", design_preview, name="design_preview"),
    # Temple services (Phase D)
    path("manage/counter/", seva_staff.counter, name="counter"),
    path("manage/counter/book/", seva_staff.counter_book, name="counter_book"),
    path("manage/counter/donate/", seva_staff.counter_donate, name="counter_donate"),
    path("manage/bookings/", seva_staff.bookings, name="bookings"),
    path("manage/sevas/", seva_staff.seva_list, name="sevas"),
    path("manage/sevas/new/", seva_staff.seva_edit, name="seva_new"),
    path("manage/sevas/fields/", seva_staff.seva_fields, name="seva_fields"),
    path("manage/sevas/<uuid:seva_id>/", seva_staff.seva_edit, name="seva_edit"),
    path("manage/calendar/", donation_views.calendar_page, name="calendar"),
    path("manage/donations/", donation_views.donation_list, name="donations"),
    path("manage/campaigns/", donation_views.campaigns_page, name="campaigns"),
    path("manage/campaigns/new/", donation_views.campaign_edit, name="campaign_new"),
    path(
        "manage/campaigns/<uuid:campaign_id>/", donation_views.campaign_edit, name="campaign_edit"
    ),
    path("manage/tax/", donation_views.tax_page, name="tax"),
    path("manage/reports/", report_views.reports_page, name="reports"),
    path("manage/reports/<slug:kind>.csv", report_views.report_csv, name="report_csv"),
    path("manage/receipts/<uuid:receipt_id>/", receipt_views.staff_receipt, name="staff_receipt"),
    path(
        "manage/receipts/<uuid:receipt_id>/pdf/",
        receipt_views.staff_receipt_pdf,
        name="staff_receipt_pdf",
    ),
    path("sevas/", seva_public.seva_list, name="public_sevas"),
    path("sevas/<uuid:seva_id>/", seva_public.seva_book, name="public_seva"),
    path("calendar/", seva_public.festival_calendar, name="public_calendar"),
    path("donate/", seva_public.donate, name="public_donate"),
    path("campaigns/<slug:slug>/", seva_public.campaign_detail, name="public_campaign"),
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
