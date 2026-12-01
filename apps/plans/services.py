"""Plan lookup, server-storage usage and quota enforcement."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from django.conf import settings
from django.db.models import Sum
from django.utils import timezone

from apps.audit import service as audit
from apps.tenants.models import Tenant

from .models import StoragePlan, TenantPlan


class QuotaError(Exception):
    code = "server_quota_exceeded"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.user_message = message


class FileTooLarge(QuotaError):
    code = "file_too_large"


class VideoNotAllowed(QuotaError):
    code = "video_not_allowed"


def _fmt(size: int) -> str:
    from django.template.defaultfilters import filesizeformat

    return str(filesizeformat(size))


def ensure_default_plans() -> None:
    """Create the starting plans if the table is empty (fresh or flushed database).
    Never touches existing plans – admins own those."""
    if StoragePlan.objects.exists():
        return
    from .defaults import DEFAULT_PLANS

    for code, name, rupees, quota, max_upload, video, default, order in DEFAULT_PLANS:
        StoragePlan.objects.get_or_create(
            code=code,
            defaults={
                "name": name,
                "monthly_price_paise": rupees * 100,
                "storage_quota_bytes": quota,
                "max_upload_bytes": max_upload,
                "allow_video": video,
                "allow_gateways": rupees > 0,
                "max_resources": None if rupees > 0 else 1,
                "is_default": default,
                "sort_order": order,
            },
        )


def default_plan() -> StoragePlan:
    ensure_default_plans()
    plan = StoragePlan.objects.filter(is_default=True, is_active=True).first()
    if plan is None:  # misconfiguration: fail safe with the smallest active plan
        plan = StoragePlan.objects.filter(is_active=True).order_by("storage_quota_bytes").first()
    if plan is None:
        raise RuntimeError("No active storage plan is configured")
    return plan


def plan_for(tenant: Tenant) -> StoragePlan:
    assignment = TenantPlan.objects.select_related("plan").filter(tenant=tenant).first()
    if assignment is None:
        return default_plan()
    if assignment.valid_until and assignment.valid_until < timezone.localdate():
        return default_plan()  # lapsed paid plan falls back to the free plan
    return assignment.plan


def server_usage_bytes(tenant: Tenant) -> int:
    """Everything this mutt keeps on OUR storage: Files-area files on the server and all
    website photos/documents (videos included)."""
    from apps.cms.models import TenantDocument, TenantImage, TenantSite
    from apps.documents.models import FileStatus, StorageKind, StoredFile
    from apps.tenants.context import tenant_context

    with tenant_context(tenant):
        files = (
            StoredFile.objects.filter(
                backend__in=[StorageKind.LOCAL, StorageKind.S3],
                status__in=[FileStatus.STORED, FileStatus.PENDING],
            ).aggregate(total=Sum("size"))["total"]
            or 0
        )
    site = TenantSite.objects.filter(tenant=tenant).first()
    media = 0
    if site is not None:
        media += (
            TenantImage.objects.filter(collection=site.collection).aggregate(
                total=Sum("file_size")
            )["total"]
            or 0
        )
        media += (
            TenantDocument.objects.filter(collection=site.collection).aggregate(
                total=Sum("file_size")
            )["total"]
            or 0
        )
    return int(files) + int(media)


@dataclass(frozen=True)
class Usage:
    plan: StoragePlan
    used: int
    limit: int

    @property
    def percent(self) -> int:
        return min(100, round(100 * self.used / self.limit)) if self.limit else 100

    @property
    def free(self) -> int:
        return max(0, self.limit - self.used)


def usage(tenant: Tenant) -> Usage:
    plan = plan_for(tenant)
    return Usage(plan, server_usage_bytes(tenant), plan.storage_quota_bytes)


def check_upload(tenant: Tenant, size: int, *, on_server: bool, is_video: bool = False) -> None:
    """Raise a QuotaError (with a plain-language message) if this upload is not allowed."""
    plan = plan_for(tenant)
    if is_video and not plan.allow_video:
        raise VideoNotAllowed(f"Videos are not included in the {plan.name} plan.")
    limit = min(plan.max_upload_bytes, settings.UPLOAD_HARD_LIMIT_BYTES)
    if size > limit:
        raise FileTooLarge(
            f"This file is {_fmt(size)}. The largest file allowed on the {plan.name} plan "
            f"is {_fmt(limit)}."
        )
    if on_server:
        used = server_usage_bytes(tenant)
        if used + size > plan.storage_quota_bytes:
            raise QuotaError(
                f"Server storage is full ({_fmt(used)} of {_fmt(plan.storage_quota_bytes)} "
                f"on the {plan.name} plan). Delete some files, save to Google Drive, "
                "or move to a bigger plan."
            )


def assign_plan(
    *, actor: Any, tenant: Tenant, plan: StoragePlan, valid_until: Any = None, note: str = ""
) -> TenantPlan:
    from apps.identity.permissions import require_platform_capability
    from apps.identity.roles import PlatformCapability

    require_platform_capability(actor, PlatformCapability.MANAGE_PLANS)
    assignment, _ = TenantPlan.objects.update_or_create(
        tenant=tenant,
        defaults={
            "plan": plan,
            "valid_until": valid_until,
            "assigned_by": actor,
            "note": note[:200],
        },
    )
    audit.record(
        "plan.assigned",
        tenant=tenant,
        actor=actor,
        metadata={"plan": plan.code, "valid_until": str(valid_until or "")},
    )
    return assignment
