import uuid

from django.contrib import messages
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods, require_POST

from apps.audit import service as audit
from apps.identity.decorators import platform_capability_required
from apps.identity.roles import PlatformCapability
from apps.tenants.models import Tenant

from . import services
from .forms import AssignPlanForm, PlanForm
from .models import StoragePlan, TenantPlan


@platform_capability_required(PlatformCapability.MANAGE_PLANS)
def plan_list(request: HttpRequest) -> HttpResponse:
    plans = StoragePlan.objects.all()
    counts = {p.pk: TenantPlan.objects.filter(plan=p).count() for p in plans}
    return render(request, "plans/list.html", {"plans": plans, "counts": counts})


@platform_capability_required(PlatformCapability.MANAGE_PLANS)
@require_http_methods(["GET", "POST"])
def plan_edit(request: HttpRequest, plan_id: int | None = None) -> HttpResponse:
    plan = get_object_or_404(StoragePlan, pk=plan_id) if plan_id else None
    form = PlanForm(request.POST or None, instance=plan)
    if request.method == "POST" and form.is_valid():
        saved = form.save()
        if not saved.code:
            saved.code = f"plan-{saved.pk}"
            saved.save(update_fields=["code"])
        audit.record(
            "plan.saved",
            actor=request.user,
            object_type="plans.storageplan",
            object_id=str(saved.pk),
            metadata={
                "storage_bytes": saved.storage_quota_bytes,
                "max_upload_bytes": saved.max_upload_bytes,
                "price_paise": saved.monthly_price_paise,
            },
        )
        messages.success(request, _("Plan saved."))
        return redirect("plans:list")
    return render(request, "plans/edit.html", {"form": form, "plan": plan})


@platform_capability_required(PlatformCapability.MANAGE_PLANS)
@require_POST
def assign(request: HttpRequest, tenant_id: uuid.UUID) -> HttpResponse:
    tenant = get_object_or_404(Tenant, pk=tenant_id)
    form = AssignPlanForm(request.POST)
    if form.is_valid():
        services.assign_plan(
            actor=request.user,
            tenant=tenant,
            plan=form.cleaned_data["plan"],
            valid_until=form.cleaned_data["valid_until"],
            note=form.cleaned_data["note"],
        )
        messages.success(request, _("Plan updated."))
    return redirect("onboarding:review_detail", tenant_id=tenant.pk)
