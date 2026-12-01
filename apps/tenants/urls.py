"""Tenant-scoped routes. Mounted at /<tenant_slug>/ (path mode) and at / on
{slug}.{base-domain} (host mode). Views get the tenant from request.tenant only."""

from django.urls import path, re_path

from apps.cms.media_views import design_page, design_preview, media_page, news_page
from apps.cms.views import serve_tenant_page
from apps.documents import views as document_views
from apps.donations import views as donation_views
from apps.integrations import views as integration_views
from apps.onboarding import views as onboarding_views
from apps.payments import public_views as pay_public
from apps.payments import staff_views as pay_staff
from apps.receipts import reports as report_views
from apps.receipts import views as receipt_views
from apps.reservations import public_views as hall_public
from apps.reservations import staff_views as hall_staff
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
    # Payments (Phase E)
    path("manage/payments/", pay_staff.verify_page, name="payments"),
    path("manage/payments/bank/", pay_staff.bank_page, name="payments_bank"),
    path("manage/payments/all/", pay_staff.payment_list, name="payments_all"),
    path("manage/payments/exceptions/", pay_staff.exceptions_page, name="payments_exceptions"),
    path("manage/payments/settings/", pay_staff.settings_page, name="payments_settings"),
    path("manage/payments/settings/upi-qr/", pay_staff.staff_upi_qr, name="payments_qr"),
    path("manage/payments/<uuid:payment_id>/", pay_staff.payment_detail, name="payment"),
    # Halls & rooms (Phase F)
    path("manage/reservations/", hall_staff.reservations_page, name="reservations"),
    path("manage/reservations/new/", hall_staff.reservation_new, name="reservation_new"),
    path(
        "manage/reservations/<uuid:reservation_id>/",
        hall_staff.reservation_detail,
        name="reservation",
    ),
    path("manage/halls/", hall_staff.resources_page, name="resources"),
    path("manage/halls/new/", hall_staff.resource_edit, name="resource_new"),
    path("manage/halls/<uuid:resource_id>/", hall_staff.resource_edit, name="resource"),
    path("halls/", hall_public.halls, name="public_halls"),
    path("halls/<uuid:resource_id>/", hall_public.hall_book, name="public_hall"),
    path("pay/upi-qr/", pay_public.upi_qr_image, name="pay_upi_qr"),
    path("pay/<uuid:token>/", pay_public.pay_page, name="pay"),
    path("pay/<uuid:token>/return/", pay_public.gateway_return, name="pay_return"),
    path("pay/<uuid:token>/qr.svg", pay_public.amount_qr, name="pay_qr"),
    path("pay/<uuid:token>/gateway/<str:provider>/", pay_public.start_gateway, name="pay_gateway"),
    path(
        "pay/<uuid:token>/test-checkout/<uuid:attempt_id>/",
        pay_public.test_checkout,
        name="pay_test_checkout",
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
