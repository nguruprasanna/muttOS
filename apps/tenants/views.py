from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from apps.audit.models import AuditEvent
from apps.identity.decorators import tenant_capability_required
from apps.identity.models import TenantMembership
from apps.identity.permissions import tenant_capabilities
from apps.identity.roles import Capability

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
            .order_by("role", "user__display_name")
        )
    if Capability.AUDIT_VIEW in caps:
        context["audit_events"] = AuditEvent.objects.filter(tenant_id=tenant.pk)[:20]
    return render(request, "tenants/manage.html", context)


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
