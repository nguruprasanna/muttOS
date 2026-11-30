from urllib.parse import urlencode

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods, require_POST

from apps.identity.decorators import recent_auth_required, tenant_capability_required
from apps.identity.roles import Capability
from apps.tenants.models import Tenant
from apps.tenants.routing import request_tenant_reverse, tenant_reverse

from . import services
from .models import IntegrationStatus


@tenant_capability_required(Capability.INTEGRATION_MANAGE)
def integrations_page(request: HttpRequest) -> HttpResponse:
    tenant = request.tenant  # type: ignore[attr-defined]
    return render(
        request,
        "integrations/page.html",
        {
            "account": services.get_account(tenant),
            "enabled": services.drive_enabled(),
            "fake_mode": settings.GOOGLE_DRIVE_MODE == "fake",
            "CONNECTED": IntegrationStatus.CONNECTED,
        },
    )


@require_POST
@tenant_capability_required(Capability.INTEGRATION_MANAGE)
@recent_auth_required
def connect_google(request: HttpRequest) -> HttpResponse:
    try:
        url = services.start_connect(request, request.tenant)  # type: ignore[attr-defined]
    except services.OAuthError as exc:
        messages.error(request, exc.user_message)
        return redirect(request_tenant_reverse(request, "tenant:integrations"))
    return HttpResponseRedirect(url)


@require_POST
@tenant_capability_required(Capability.INTEGRATION_MANAGE)
@recent_auth_required
def disconnect_google(request: HttpRequest) -> HttpResponse:
    services.disconnect(actor=request.user, tenant=request.tenant)  # type: ignore[attr-defined]
    messages.success(
        request,
        _(
            "Google Drive disconnected. Files already in your Drive stay "
            "there; new files will be kept on platform storage."
        ),
    )
    return redirect(request_tenant_reverse(request, "tenant:integrations"))


@require_POST
@tenant_capability_required(Capability.INTEGRATION_MANAGE)
def check_google(request: HttpRequest) -> HttpResponse:
    status = services.check_health(request.tenant)  # type: ignore[attr-defined]
    if status is not None and status.ok:
        messages.success(request, _("Google Drive is working."))
    else:
        messages.error(request, _("Google Drive is not working. Please reconnect."))
    return redirect(request_tenant_reverse(request, "tenant:integrations"))


@login_required
def oauth_callback(request: HttpRequest) -> HttpResponse:
    pending = request.session.get(services.SESSION_KEY) or {}
    tenant_id = pending.get("tenant_id")
    fallback_tenant = Tenant.objects.filter(pk=tenant_id).first() if tenant_id else None
    try:
        tenant = services.complete_connect(
            request,
            code=request.GET.get("code", ""),
            state=request.GET.get("state", ""),
            error=request.GET.get("error", ""),
        )
    except services.OAuthError as exc:
        messages.error(request, exc.user_message)
        if fallback_tenant is None:
            return redirect("home")
        return redirect(tenant_reverse("tenant:integrations", fallback_tenant))
    messages.success(request, _("Google Drive connected. New files will be saved in your Drive."))
    return redirect(tenant_reverse("tenant:integrations", tenant))


@login_required
@require_http_methods(["GET", "POST"])
def fake_authorize(request: HttpRequest) -> HttpResponse:
    """Local stand-in for Google's consent screen (GOOGLE_DRIVE_MODE=fake only)."""
    if settings.GOOGLE_DRIVE_MODE != "fake":
        raise Http404
    params = request.GET
    redirect_uri, state = params.get("redirect_uri", ""), params.get("state", "")
    if redirect_uri != settings.GOOGLE_OAUTH_REDIRECT_URI:
        raise Http404  # same rule as Google: only the registered redirect URI
    if request.method == "POST":
        if request.POST.get("decision") != "allow":
            return HttpResponseRedirect(
                f"{redirect_uri}?{urlencode({'error': 'access_denied', 'state': state})}"
            )
        from .fake_google import FakeGoogle

        code = FakeGoogle.from_settings().issue_code(
            code_challenge=params.get("code_challenge", ""),
            scope=params.get("scope", ""),
            email=request.POST.get("email") or "mutt-drive@example.test",
            redirect_uri=redirect_uri,
        )
        return HttpResponseRedirect(f"{redirect_uri}?{urlencode({'code': code, 'state': state})}")
    return render(request, "integrations/fake_consent.html", {"scope": params.get("scope", "")})
