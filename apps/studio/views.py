"""Platform console: dashboard, mutts, AI Website Studio, team."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.http import require_http_methods, require_POST

from apps.audit import service as audit
from apps.cms.models import TenantSite
from apps.identity.decorators import platform_capability_required
from apps.identity.models import User
from apps.identity.normalize import normalize_email
from apps.identity.permissions import has_platform_capability
from apps.identity.roles import PlatformCapability, PlatformRole
from apps.tenants.models import PublicationStatus, Tenant, TenantStatus

from . import services
from .forms import AddMuttForm, AskForm, TeamInviteForm
from .models import MessageRole, MessageStatus, SiteOption, StudioMessage

P = PlatformCapability


def _cards(tenants: Any) -> list[dict[str, Any]]:
    sites = {
        s.tenant_id: s
        for s in TenantSite.objects.filter(tenant__in=tenants).select_related("home_page")
    }
    cards = []
    for tenant in tenants:
        site = sites.get(tenant.pk)
        home = site.home_page.specific if site else None
        cover = None
        if home is not None and home.hero_image_id:
            try:
                cover = home.hero_image.get_rendition("fill-600x240").url
            except Exception:
                cover = None
        cards.append(
            {
                "t": tenant,
                "home": home,
                "cover": cover,
                "palette": (home.palette if home else "SAFFRON").lower(),
                "template": home.get_site_template_display().split(" –")[0] if home else "",
                "live": tenant.is_public,
            }
        )
    return cards


@platform_capability_required(P.VIEW_TENANTS)
def dashboard(request: HttpRequest) -> HttpResponse:
    tenants = Tenant.objects.all()
    week = timezone.now() - timedelta(days=7)
    stats = {
        "total": tenants.count(),
        "live": tenants.filter(
            status=TenantStatus.VERIFIED, publication_status=PublicationStatus.PUBLISHED
        ).count(),
        "review": tenants.filter(
            status__in=[TenantStatus.SUBMITTED, TenantStatus.UNDER_REVIEW]
        ).count(),
        "drafts": tenants.filter(status=TenantStatus.DRAFT).count(),
        "ai_week": StudioMessage.objects.filter(
            role=MessageRole.AI, status=MessageStatus.DONE, created_at__gte=week
        ).count(),
    }
    recent = _cards(list(tenants.order_by("-updated_at")[:6]))
    return render(
        request, "console/dashboard.html", {"stats": stats, "recent": recent, "nav": "dashboard"}
    )


@platform_capability_required(P.VIEW_TENANTS)
def mutts(request: HttpRequest) -> HttpResponse:
    tenants = Tenant.objects.all().order_by("name")
    query = request.GET.get("q", "").strip()
    status = request.GET.get("status", "")
    if query:
        tenants = tenants.filter(
            Q(name__icontains=query)
            | Q(locality__icontains=query)
            | Q(primary_slug__icontains=query)
        )
    if status in TenantStatus.values:
        tenants = tenants.filter(status=status)
    return render(
        request,
        "console/mutts.html",
        {
            "cards": _cards(list(tenants[:120])),
            "q": query,
            "status": status,
            "statuses": TenantStatus.choices,
            "nav": "mutts",
        },
    )


@platform_capability_required(P.ADD_TENANTS)
@require_http_methods(["GET", "POST"])
def mutt_new(request: HttpRequest) -> HttpResponse:
    form = AddMuttForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            tenant = services.add_mutt(
                actor=request.user,
                name=data["name"],
                slug=data["slug"],
                locality=data["locality"],
                state=data["state"],
                default_language=data["default_language"],
                tradition=data["tradition"],
                brief=data["brief"],
                address=data["address"],
                phone=data["phone"],
            )
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            messages.success(request, _("Mutt added. The AI is designing four website options."))
            return redirect("studio:workspace", tenant_id=tenant.pk)
    return render(request, "console/mutt_new.html", {"form": form, "nav": "new"})


def _workspace_context(request: HttpRequest, tenant: Tenant) -> dict[str, Any]:
    project = services.project_for(tenant, request.user)
    history = list(project.messages.select_related("author"))
    latest = next(
        (
            m
            for m in reversed(history)
            if m.role == MessageRole.AI and m.status == MessageStatus.DONE and m.result
        ),
        None,
    )
    pending = next((m for m in history if m.status == MessageStatus.PENDING), None)
    options = list(latest.options.all()) if latest else []
    site = TenantSite.objects.filter(tenant=tenant).select_related("home_page").first()
    home = site.home_page.specific if site else None
    return {
        "t": tenant,
        "project": project,
        "history": history,
        "latest": latest,
        "pending": pending,
        "options": options,
        "home": home,
        "form": AskForm(),
        "can_verify": has_platform_capability(request.user, P.VERIFY_TENANTS),
        "suggestions": [
            _("Make it more festive"),
            _("Calmer and simpler, for older devotees"),
            _("Put the next festival first"),
            _("Use green and gold colours"),
            _("Shorter welcome text"),
            _("Write the welcome in Kannada"),
        ],
        "nav": "mutts",
    }


@platform_capability_required(P.USE_STUDIO)
def workspace(request: HttpRequest, tenant_id: uuid.UUID) -> HttpResponse:
    tenant = get_object_or_404(Tenant, pk=tenant_id)
    return render(request, "console/studio.html", _workspace_context(request, tenant))


@require_POST
@platform_capability_required(P.USE_STUDIO)
def ask(request: HttpRequest, tenant_id: uuid.UUID) -> HttpResponse:
    tenant = get_object_or_404(Tenant, pk=tenant_id)
    form = AskForm(request.POST)
    if form.is_valid():
        try:
            services.ask(
                project=services.project_for(tenant, request.user),
                actor=request.user,
                instruction=form.cleaned_data["instruction"],
            )
        except ValueError as exc:
            messages.error(request, str(exc))
    return redirect("studio:workspace", tenant_id=tenant.pk)


@platform_capability_required(P.USE_STUDIO)
def message_status(
    request: HttpRequest, tenant_id: uuid.UUID, message_id: uuid.UUID
) -> JsonResponse:
    message = get_object_or_404(StudioMessage, pk=message_id, project__tenant_id=tenant_id)
    return JsonResponse({"status": message.status, "error": message.error})


@xframe_options_sameorigin
@platform_capability_required(P.USE_STUDIO)
def option_preview(request: HttpRequest, option_id: uuid.UUID) -> HttpResponse:
    from apps.cms.sitevm import build_from_spec

    option = get_object_or_404(
        SiteOption.objects.select_related("message__project__tenant"), pk=option_id
    )
    home = TenantSite.objects.get(tenant=option.message.project.tenant).home_page.specific
    site = build_from_spec(home, request, option.spec["content"], option.spec["option"])
    response = render(request, "sites/home.html", {"site": site, "is_home": True})
    from django.conf import settings

    response["Content-Security-Policy"] = settings.CONTENT_SECURITY_POLICY.replace(
        "frame-ancestors 'none'", "frame-ancestors 'self'"
    )
    response["Cache-Control"] = "private, no-store"
    return response


@require_POST
@platform_capability_required(P.USE_STUDIO)
def option_apply(request: HttpRequest, option_id: uuid.UUID) -> HttpResponse:
    option = get_object_or_404(
        SiteOption.objects.select_related("message__project__tenant"), pk=option_id
    )
    publish = request.POST.get("publish") == "1"
    services.apply_option(option=option, actor=request.user, publish=publish)
    tenant = option.message.project.tenant
    if publish and not tenant.is_public:
        messages.success(
            request,
            _(
                "Design applied. It will be visible to devotees once the "
                "mutt is verified and its website is switched on."
            ),
        )
    elif publish:
        messages.success(request, _("Design applied and live on the website."))
    else:
        messages.success(request, _("Saved as a draft in the website editor."))
    return redirect("studio:workspace", tenant_id=tenant.pk)


@platform_capability_required(P.MANAGE_TEAM)
@require_http_methods(["GET", "POST"])
def team(request: HttpRequest) -> HttpResponse:
    form = TeamInviteForm(request.POST or None)
    if request.method == "POST":
        if "remove" in request.POST:
            member = get_object_or_404(User, pk=request.POST["remove"])
            if member.pk == request.user.pk:
                raise PermissionDenied("You cannot remove yourself")
            member.platform_role = ""
            member.save(update_fields=["platform_role"])
            audit.record(
                "team.removed",
                actor=request.user,
                object_type="identity.user",
                object_id=str(member.pk),
            )
            messages.success(request, _("Removed from the team."))
            return redirect("studio:team")
        if form.is_valid():
            email = normalize_email(form.cleaned_data["email"])
            member = User.objects.filter(email=email).first() or User.objects.create_user(
                email=email, first_name=form.cleaned_data["name"]
            )
            if member.pk == request.user.pk:
                raise PermissionDenied("You cannot change your own role")
            member.platform_role = form.cleaned_data["role"]
            member.save(update_fields=["platform_role"])
            audit.record(
                "team.role_set",
                actor=request.user,
                object_type="identity.user",
                object_id=str(member.pk),
                metadata={"role": member.platform_role},
            )
            messages.success(
                request,
                _(
                    "Saved. They can sign in with Google, Microsoft or "
                    "an email code using %(email)s."
                )
                % {"email": email},
            )
            return redirect("studio:team")
    members = User.objects.exclude(platform_role="").order_by("platform_role", "email")
    return render(
        request,
        "console/team.html",
        {"form": form, "members": members, "roles": dict(PlatformRole.choices), "nav": "team"},
    )
