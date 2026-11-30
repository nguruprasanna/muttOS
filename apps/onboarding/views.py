"""Registration, field onboarding, evidence and the platform verification queue.

Views are thin: every rule lives in apps.onboarding.services / permissions and in the
tenant lifecycle service."""

import uuid
from typing import Any

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.http import FileResponse, Http404, HttpRequest, HttpResponse
from django.http.response import HttpResponseBase
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods, require_POST

from apps.identity.decorators import platform_capability_required, tenant_capability_required
from apps.identity.roles import Capability, PlatformCapability
from apps.tenants import services as tenant_services
from apps.tenants.models import Tenant, TenantStatus
from apps.tenants.routing import request_tenant_reverse, tenant_reverse

from . import services
from .forms import (
    AssignOwnerForm,
    DocumentUploadForm,
    FieldRegistrationForm,
    MuttRegistrationForm,
    ProfileForm,
    ReasonForm,
)
from .models import FieldAssignment
from .permissions import field_volunteer_can_manage

# --- Self registration -------------------------------------------------------------------


@login_required
@require_http_methods(["GET", "POST"])
def register(request: HttpRequest) -> HttpResponse:
    from django.conf import settings

    if not settings.SELF_REGISTRATION_ENABLED:
        return render(request, "onboarding/register_soon.html", status=200)
    form = MuttRegistrationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            tenant = services.register_self(user=request.user, data=form.cleaned_data)
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            messages.success(
                request,
                _("Your mutt is registered. Next: add documents and send for verification."),
            )
            return redirect(tenant_reverse("tenant:manage", tenant))
    return render(request, "onboarding/register.html", {"form": form})


# --- Mutt staff: profile & documents -----------------------------------------------------


def _profile_initial(tenant: Tenant) -> dict[str, Any]:
    profile = services.get_profile(tenant)
    if profile is None:
        return {}
    return {f: getattr(profile, f) for f in services.PROFILE_FIELDS}


@tenant_capability_required(Capability.TENANT_MANAGE_PROFILE)
@require_http_methods(["GET", "POST"])
def tenant_profile(request: HttpRequest) -> HttpResponse:
    tenant = request.tenant  # type: ignore[attr-defined]
    form = ProfileForm(request.POST or None, initial=_profile_initial(tenant))
    if request.method == "POST" and form.is_valid():
        services.update_profile(actor=request.user, tenant=tenant, data=form.cleaned_data)
        messages.success(request, _("Saved."))
        return redirect(request_tenant_reverse(request, "tenant:manage"))
    return render(request, "onboarding/profile.html", {"form": form})


@tenant_capability_required(Capability.TENANT_MANAGE_PROFILE)
@require_http_methods(["GET", "POST"])
def tenant_documents(request: HttpRequest) -> HttpResponse:
    tenant = request.tenant  # type: ignore[attr-defined]
    form = DocumentUploadForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        try:
            services.add_document(
                actor=request.user,
                tenant=tenant,
                kind=form.cleaned_data["kind"],
                upload=form.cleaned_data["file"],
                note=form.cleaned_data["note"],
            )
        except ValidationError as exc:
            form.add_error("file", exc)
        else:
            messages.success(request, _("Document uploaded."))
            return redirect(request_tenant_reverse(request, "tenant:documents"))
    rows = [
        (d, request_tenant_reverse(request, "tenant:document", document_id=d.pk))
        for d in services.list_documents(tenant)
    ]
    return render(
        request,
        "onboarding/documents.html",
        {
            "form": form,
            "rows": rows,
            "can_upload": tenant.status in services.EVIDENCE_OPEN_STATUSES,
        },
    )


@tenant_capability_required(Capability.TENANT_MANAGE_PROFILE)
def tenant_document(request: HttpRequest, document_id: uuid.UUID) -> HttpResponseBase:
    return _document_response(request, request.tenant, document_id)  # type: ignore[attr-defined]


def _document_response(request: HttpRequest, tenant: Tenant, document_id: Any) -> FileResponse:
    try:
        document = services.open_document(
            actor=request.user, tenant=tenant, document_id=document_id
        )
    except PermissionDenied as exc:
        raise Http404 from exc
    response = FileResponse(
        document.file.open("rb"),
        as_attachment=True,
        filename=document.download_name(),
        content_type=document.content_type,
    )
    response["Cache-Control"] = "private, no-store"
    response["Content-Security-Policy"] = "default-src 'none'; sandbox"
    return response


# --- Field volunteers --------------------------------------------------------------------


@platform_capability_required(PlatformCapability.FIELD_ONBOARD)
def field_home(request: HttpRequest) -> HttpResponse:
    return render(
        request, "onboarding/field_home.html", {"tenants": services.field_tenants(request.user)}
    )


@platform_capability_required(PlatformCapability.FIELD_ONBOARD)
@require_http_methods(["GET", "POST"])
def field_new(request: HttpRequest) -> HttpResponse:
    form = FieldRegistrationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        tenant = services.register_by_field_volunteer(
            volunteer=request.user, data=form.cleaned_data
        )
        messages.success(request, _("Mutt recorded. Add photos and documents next."))
        return redirect("onboarding:field_detail", tenant_id=tenant.pk)
    return render(request, "onboarding/field_new.html", {"form": form})


def _field_tenant(request: HttpRequest, tenant_id: uuid.UUID) -> Tenant:
    """Only the volunteer who onboarded a mutt can open its field page."""
    assignment = (
        FieldAssignment.objects.select_related("tenant")
        .filter(tenant_id=tenant_id, volunteer_id=request.user.pk)
        .first()
    )
    if assignment is None:
        raise Http404
    return assignment.tenant


@platform_capability_required(PlatformCapability.FIELD_ONBOARD)
@require_http_methods(["GET", "POST"])
def field_detail(request: HttpRequest, tenant_id: uuid.UUID) -> HttpResponse:
    tenant = _field_tenant(request, tenant_id)
    editable = field_volunteer_can_manage(request.user, tenant)
    form = DocumentUploadForm(request.POST or None, request.FILES or None)
    if request.method == "POST":
        if not editable:
            raise PermissionDenied
        if form.is_valid():
            try:
                services.add_document(
                    actor=request.user,
                    tenant=tenant,
                    kind=form.cleaned_data["kind"],
                    upload=form.cleaned_data["file"],
                    note=form.cleaned_data["note"],
                )
            except ValidationError as exc:
                form.add_error("file", exc)
            else:
                messages.success(request, _("Uploaded."))
                return redirect("onboarding:field_detail", tenant_id=tenant.pk)
    rows = [(d, None) for d in services.list_documents(tenant)] if editable else []
    return render(
        request,
        "onboarding/field_detail.html",
        {"t": tenant, "form": form, "rows": rows, "editable": editable, "can_upload": editable},
    )


@platform_capability_required(PlatformCapability.FIELD_ONBOARD)
@require_POST
def field_submit(request: HttpRequest, tenant_id: uuid.UUID) -> HttpResponse:
    tenant = _field_tenant(request, tenant_id)
    try:
        tenant_services.submit_for_verification(tenant, actor=request.user)
    except (PermissionDenied, tenant_services.InvalidTransition):
        messages.error(request, _("This mutt cannot be submitted now."))
    else:
        messages.success(request, _("Sent for verification. Thank you!"))
    return redirect("onboarding:field_home")


# --- Platform verification queue ---------------------------------------------------------


@platform_capability_required(PlatformCapability.VERIFY_TENANTS)
def review_list(request: HttpRequest) -> HttpResponse:
    queue = Tenant.objects.filter(
        Q(status=TenantStatus.SUBMITTED) | Q(status=TenantStatus.UNDER_REVIEW)
    ).order_by("updated_at")
    recent = Tenant.objects.exclude(pk__in=queue).order_by("-updated_at")[:20]
    return render(request, "onboarding/review_list.html", {"queue": queue, "recent": recent})


@platform_capability_required(PlatformCapability.VERIFY_TENANTS)
def review_detail(request: HttpRequest, tenant_id: uuid.UUID) -> HttpResponse:
    tenant = get_object_or_404(Tenant, pk=tenant_id)
    packet = services.review_packet(actor=request.user, tenant=tenant)
    rows = [
        (d, reverse("onboarding:review_document", args=[tenant.pk, d.pk])) for d in packet.documents
    ]
    from apps.plans.forms import AssignPlanForm
    from apps.plans.models import TenantPlan
    from apps.plans.services import usage

    assignment = TenantPlan.objects.filter(tenant=tenant).first()
    return render(
        request,
        "onboarding/review_detail.html",
        {
            "p": packet,
            "t": tenant,
            "rows": rows,
            "reason_form": ReasonForm(),
            "owner_form": AssignOwnerForm(),
            "plan_form": AssignPlanForm(
                initial={
                    "plan": assignment.plan_id if assignment else None,
                    "valid_until": assignment.valid_until if assignment else None,
                }
            ),
            "usage": usage(tenant),
        },
    )


@platform_capability_required(PlatformCapability.VERIFY_TENANTS)
def review_document(
    request: HttpRequest, tenant_id: uuid.UUID, document_id: uuid.UUID
) -> HttpResponseBase:
    tenant = get_object_or_404(Tenant, pk=tenant_id)
    return _document_response(request, tenant, document_id)


@require_POST
@platform_capability_required(PlatformCapability.VERIFY_TENANTS)
def review_action(request: HttpRequest, tenant_id: uuid.UUID) -> HttpResponse:
    tenant = get_object_or_404(Tenant, pk=tenant_id)
    action = request.POST.get("action")
    reason = request.POST.get("reason", "")
    try:
        if action == "start_review":
            tenant_services.start_review(tenant, actor=request.user)
        elif action == "verify":
            tenant_services.verify(tenant, actor=request.user)
        elif action == "return":
            tenant_services.return_to_draft(tenant, actor=request.user, reason=reason)
        elif action == "suspend":
            tenant_services.suspend(tenant, actor=request.user, reason=reason)
        elif action == "reinstate":
            tenant_services.reinstate(tenant, actor=request.user, to_status=TenantStatus.VERIFIED)
        else:
            raise Http404
    except (tenant_services.InvalidTransition, ValidationError) as exc:
        messages.error(request, " ".join(getattr(exc, "messages", [str(exc)])))
    else:
        messages.success(request, _("Done."))
    return redirect("onboarding:review_detail", tenant_id=tenant.pk)


@require_POST
@platform_capability_required(PlatformCapability.VERIFY_TENANTS)
def review_assign_owner(request: HttpRequest, tenant_id: uuid.UUID) -> HttpResponse:
    from apps.identity.services import MembershipError

    tenant = get_object_or_404(Tenant, pk=tenant_id)
    form = AssignOwnerForm(request.POST)
    if form.is_valid():
        try:
            services.assign_owner(
                actor=request.user,
                tenant=tenant,
                email=form.cleaned_data["email"],
                name=form.cleaned_data["name"],
            )
        except MembershipError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, _("Owner assigned. They can now sign in with their email."))
    else:
        messages.error(request, _("Enter a valid email address."))
    return redirect("onboarding:review_detail", tenant_id=tenant.pk)
