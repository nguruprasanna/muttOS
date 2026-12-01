from typing import Any

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from apps.audit.models import AuditEvent
from apps.cms.models import TenantSite
from apps.identity.decorators import tenant_capability_required
from apps.identity.models import TenantMembership
from apps.identity.permissions import tenant_capabilities
from apps.identity.roles import Capability
from apps.onboarding.forms import LanguageForm

from . import services
from .routing import request_tenant_reverse


def tenant_home(request: HttpRequest) -> HttpResponse:
    """Public home page. Unpublished sites are visible only to the mutt's own staff,
    as a preview."""
    tenant = request.tenant  # type: ignore[attr-defined]
    preview = False
    if not tenant.is_public:
        if Capability.TENANT_VIEW_DASHBOARD not in tenant_capabilities(request.user, tenant):
            raise Http404
        preview = True
    return render(request, "tenants/home.html", {"preview": preview})


@tenant_capability_required(Capability.TENANT_VIEW_DASHBOARD)
def manage_dashboard(request: HttpRequest) -> HttpResponse:
    tenant = request.tenant  # type: ignore[attr-defined]
    caps = tenant_capabilities(request.user, tenant)
    context: dict[str, object] = {"caps": {c.value for c in caps}}
    if Capability.TENANT_MANAGE_MEMBERS in caps:
        context["memberships"] = (
            TenantMembership.objects.filter(is_active=True)
            .select_related("user")
            .order_by("role", "user__first_name")
        )
    if Capability.AUDIT_VIEW in caps:
        context["audit_events"] = AuditEvent.objects.filter(tenant_id=tenant.pk)[:20]
    if Capability.TENANT_MANAGE_PROFILE in caps:
        from apps.onboarding.services import get_profile, list_documents

        profile = get_profile(tenant)
        context["profile_done"] = bool(
            profile
            and profile.representative_name
            and (profile.contact_phone or profile.contact_email)
        )
        context["documents_count"] = len(list_documents(tenant))
    if Capability.DOCUMENT_VIEW in caps:
        from apps.plans.services import usage

        context["usage"] = usage(tenant)
    context.update(_today(tenant, caps))
    site = TenantSite.objects.filter(tenant=tenant).select_related("home_page").first()
    context["nav"] = "overview"
    if site is not None:
        from apps.cms.media import can_edit, gallery_for

        home = site.home_page.specific
        context["home"] = home
        context["cover"] = getattr(home, "hero_image", None)
        if can_edit(request.user, tenant):
            gallery = gallery_for(tenant)
            context["photo_count"], context["video_count"] = (
                len(gallery.photos),
                len(gallery.videos),
            )
        context["cms_edit_url"] = f"/{settings.CMS_ADMIN_PATH}pages/{site.home_page.pk}/"
        names = dict(settings.LANGUAGES)
        context["site_languages"] = [names.get(code, code) for code in site.languages]
        if Capability.CONTENT_PUBLISH in caps:
            context["language_form"] = LanguageForm()
    return render(request, "tenants/manage.html", context)


@require_POST
@tenant_capability_required(Capability.CONTENT_PUBLISH)
def add_language(request: HttpRequest) -> HttpResponse:
    from apps.cms.provisioning import enable_language

    form = LanguageForm(request.POST)
    if form.is_valid():
        enable_language(
            request.tenant,  # type: ignore[attr-defined]
            form.cleaned_data["language"],
            actor=request.user,
        )
        messages.success(
            request,
            _("Language added. Translate the pages in the website editor, then publish them."),
        )
    return _back(request)


def _back(request: HttpRequest) -> HttpResponse:
    return redirect(request_tenant_reverse(request, "tenant:manage"))


@require_POST
@tenant_capability_required(Capability.TENANT_MANAGE_PROFILE)
def submit_for_verification(request: HttpRequest) -> HttpResponse:
    try:
        services.submit_for_verification(request.tenant, actor=request.user)  # type: ignore[attr-defined]
    except services.InvalidTransition:
        messages.error(request, _("This application cannot be submitted right now."))
    else:
        messages.success(request, _("Sent for verification. We will contact you soon."))
    return _back(request)


@require_POST
@tenant_capability_required(Capability.TENANT_PUBLISH)
def set_publication(request: HttpRequest) -> HttpResponse:
    publish = request.POST.get("publish") == "1"
    try:
        services.set_publication(
            request.tenant,  # type: ignore[attr-defined]
            actor=request.user,
            published=publish,
        )
    except services.InvalidTransition:
        messages.error(request, _("The site can be published after verification."))
    except PermissionDenied:
        raise
    else:
        messages.success(
            request, _("Website is now live.") if publish else _("Website is now hidden.")
        )
    return _back(request)


def mutt_login(request: HttpRequest) -> HttpResponse:
    """/{slug}/login/: the one sign-in page, coming back to this mutt's dashboard."""
    from urllib.parse import urlencode

    from django.http import HttpResponseRedirect
    from django.urls import reverse

    from apps.tenants.routing import request_tenant_reverse

    manage = request_tenant_reverse(request, "tenant:manage")
    if request.user.is_authenticated:
        return HttpResponseRedirect(manage)
    return HttpResponseRedirect(f"{reverse('identity:login')}?{urlencode({'next': manage})}")


def _today(tenant: Any, caps: Any) -> dict[str, object]:
    """The admin home's "today" panel (blueprint): sevas today, unpaid reservations,
    new donations, upcoming festivals. Each part only for roles that may see it."""
    from django.db.models import Count, Sum
    from django.utils import timezone

    from apps.calendars.services import upcoming
    from apps.sevas.models import BookingStatus, SevaBooking, SevaInstance
    from apps.tenants.context import tenant_context

    today = timezone.localdate()
    data: dict[str, object] = {"today": today, "festivals": upcoming(tenant, within_days=14)[:5]}
    with tenant_context(tenant):
        if Capability.SEVA_OPERATE in caps or Capability.SEVA_MANAGE in caps:
            data["today_sevas"] = list(
                SevaInstance.objects.filter(date=today, booked__gt=0).select_related("seva")
            )
            data["reserved"] = SevaBooking.objects.filter(status=BookingStatus.RESERVED).count()
        if Capability.DONATION_VIEW in caps:
            from apps.donations.models import Donation, DonationStatus

            data["donations_today"] = Donation.objects.filter(
                received_at__date=today, status=DonationStatus.RECORDED
            ).aggregate(total=Sum("amount_paise"), n=Count("id"))
    return data
