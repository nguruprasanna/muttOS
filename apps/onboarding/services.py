"""Registration (self / field), profile, evidence and review – all state changes here."""

from dataclasses import dataclass
from typing import Any

from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import UploadedFile
from django.db import transaction

from apps.audit import service as audit
from apps.core.uploads import validate_upload
from apps.identity.models import User
from apps.identity.normalize import normalize_email
from apps.identity.permissions import require_platform_capability
from apps.identity.roles import PlatformCapability
from apps.tenants import services as tenant_services
from apps.tenants.context import tenant_context
from apps.tenants.models import Tenant, TenantStatus

from .models import FieldAssignment, OnboardingSource, TenantProfile, VerificationDocument
from .permissions import can_manage_onboarding, can_review

TENANT_FIELDS = ("name", "slug", "locality", "state", "tradition", "default_language")
PROFILE_FIELDS = (
    "representative_name",
    "representative_role",
    "contact_phone",
    "contact_email",
    "address",
    "latitude",
    "longitude",
    "parent_matha",
    "legal_entity_type",
    "registration_number",
    "opening_hours_note",
    "field_notes",
)
EVIDENCE_OPEN_STATUSES = (TenantStatus.DRAFT, TenantStatus.SUBMITTED, TenantStatus.UNDER_REVIEW)


def _split(data: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    tenant_data = {k: data[k] for k in TENANT_FIELDS if k in data}
    profile_data = {k: data[k] for k in PROFILE_FIELDS if k in data and data[k] is not None}
    return tenant_data, profile_data


@transaction.atomic
def register_self(*, user: Any, data: dict[str, Any]) -> Tenant:
    tenant_data, profile_data = _split(data)
    tenant = tenant_services.register_tenant(registrant=user, **tenant_data)
    with tenant_context(tenant):
        TenantProfile.objects.create(source=OnboardingSource.SELF, **profile_data)
    return tenant


@transaction.atomic
def register_by_field_volunteer(*, volunteer: Any, data: dict[str, Any]) -> Tenant:
    require_platform_capability(volunteer, PlatformCapability.FIELD_ONBOARD)
    tenant_data, profile_data = _split(data)
    tenant = tenant_services.register_tenant(
        registrant=volunteer, make_registrant_owner=False, **tenant_data
    )
    FieldAssignment.objects.create(tenant=tenant, volunteer=volunteer)
    with tenant_context(tenant):
        TenantProfile.objects.create(source=OnboardingSource.FIELD, **profile_data)
        audit.record("onboarding.field_registered", obj=tenant, actor=volunteer)
    return tenant


def get_profile(tenant: Tenant) -> TenantProfile | None:
    with tenant_context(tenant):
        return TenantProfile.objects.first()


@transaction.atomic
def update_profile(*, actor: Any, tenant: Tenant, data: dict[str, Any]) -> TenantProfile:
    if not can_manage_onboarding(actor, tenant):
        raise PermissionDenied
    with tenant_context(tenant):
        profile = TenantProfile.objects.select_for_update().first()
        if profile is None:
            profile = TenantProfile(source=OnboardingSource.SELF)
        changed = []
        for field in PROFILE_FIELDS:
            if field in data and getattr(profile, field) != data[field]:
                setattr(profile, field, data[field])
                changed.append(field)
        profile.full_clean(exclude=["tenant"])
        profile.save()
        if changed:
            # Field NAMES only – values may be personal data.
            audit.record(
                "onboarding.profile_updated", obj=profile, actor=actor, metadata={"fields": changed}
            )
        return profile


@transaction.atomic
def add_document(
    *, actor: Any, tenant: Tenant, kind: str, upload: UploadedFile, note: str = ""
) -> VerificationDocument:
    if not can_manage_onboarding(actor, tenant):
        raise PermissionDenied
    if tenant.status not in EVIDENCE_OPEN_STATUSES:
        raise ValidationError("Documents can be added until verification is complete.")
    checked = validate_upload(upload)
    with tenant_context(tenant):
        document = VerificationDocument(
            kind=kind,
            content_type=checked.content_type,
            size=checked.size,
            sha256=checked.sha256,
            note=note[:250],
            uploaded_by=actor,
        )
        document.tenant = tenant
        document.file.save(f"upload.{checked.extension}", upload, save=False)
        try:
            document.save()
        except Exception:
            document.file.storage.delete(document.file.name)
            raise
        audit.record(
            "onboarding.document_added",
            obj=document,
            actor=actor,
            metadata={"kind": kind, "size": checked.size},
        )
        return document


def list_documents(tenant: Tenant) -> list[VerificationDocument]:
    with tenant_context(tenant):
        return list(VerificationDocument.objects.all())


def open_document(*, actor: Any, tenant: Tenant, document_id: Any) -> VerificationDocument:
    """Authorize and audit access to one evidence file."""
    reviewer = can_review(actor)
    if not (reviewer or can_manage_onboarding(actor, tenant)):
        raise PermissionDenied
    with tenant_context(tenant):
        document = VerificationDocument.objects.filter(pk=document_id).first()
        if document is None:
            raise PermissionDenied  # same answer whether it exists elsewhere or not
        audit.record(
            "onboarding.document_viewed",
            obj=document,
            actor=actor,
            metadata={"as_platform_reviewer": reviewer},
        )
    return document


@dataclass
class ReviewPacket:
    tenant: Tenant
    profile: TenantProfile | None
    documents: list[VerificationDocument]
    has_owner: bool


def review_packet(*, actor: Any, tenant: Tenant) -> ReviewPacket:
    """Platform reviewer's read of a mutt's private onboarding data (audited)."""
    from apps.identity.models import TenantMembership
    from apps.identity.roles import Role

    if not can_review(actor):
        raise PermissionDenied
    with tenant_context(tenant):
        packet = ReviewPacket(
            tenant=tenant,
            profile=TenantProfile.objects.first(),
            documents=list(VerificationDocument.objects.all()),
            has_owner=TenantMembership.objects.filter(
                role=Role.TENANT_OWNER, is_active=True
            ).exists(),
        )
        audit.record("verification.viewed", obj=tenant, actor=actor)
    return packet


def assign_owner(*, actor: Any, tenant: Tenant, email: str, name: str = "") -> User:
    from apps.identity.services import assign_owner_by_platform

    address = normalize_email(email)
    user = User.objects.filter(email=address).first()
    if user is None:
        user = User.objects.create_user(email=address, first_name=name.strip())
    assign_owner_by_platform(actor=actor, tenant=tenant, user=user)
    return user


def field_tenants(volunteer: Any) -> list[Tenant]:
    return list(
        Tenant.objects.filter(field_assignment__volunteer=volunteer).order_by("-created_at")
    )
