"""Tenant lifecycle: registration, verification state machine, publication, slugs.

All state changes go through these functions (never through model.save() in views),
lock the tenant row, check authorization explicitly and write an audit event.
"""

from typing import Any

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.utils import timezone

from apps.audit import service as audit

from .context import tenant_context
from .models import PublicationStatus, Tenant, TenantSlugAlias, TenantStatus
from .validators import validate_tenant_slug

S = TenantStatus


class InvalidTransition(Exception):
    pass


# target -> allowed source states
_TRANSITIONS: dict[TenantStatus, frozenset[TenantStatus]] = {
    S.SUBMITTED: frozenset({S.DRAFT}),
    S.UNDER_REVIEW: frozenset({S.SUBMITTED}),
    S.VERIFIED: frozenset({S.UNDER_REVIEW, S.SUSPENDED}),
    S.DRAFT: frozenset({S.SUBMITTED, S.UNDER_REVIEW, S.SUSPENDED}),
    S.SUSPENDED: frozenset({S.DRAFT, S.SUBMITTED, S.UNDER_REVIEW, S.VERIFIED}),
}


def _lock(tenant: Tenant) -> Tenant:
    return Tenant.objects.select_for_update().get(pk=tenant.pk)


def _lock_slug(slug: str) -> None:
    """Serialise concurrent claims of the same slug across Tenant and alias tables."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", ["tenant-slug:" + slug])


def _slug_taken(slug: str, *, except_tenant: Tenant | None = None) -> bool:
    tenants = Tenant.objects.filter(primary_slug=slug)
    aliases = TenantSlugAlias.objects.filter(slug=slug)
    if except_tenant is not None:
        tenants = tenants.exclude(pk=except_tenant.pk)
        aliases = aliases.exclude(tenant=except_tenant)
    return tenants.exists() or aliases.exists()


def register_tenant(
    *,
    registrant: Any,
    name: str,
    slug: str,
    locality: str,
    state: str,
    tradition: str = "",
    default_language: str = "en",
    make_registrant_owner: bool = True,
) -> Tenant:
    """Create a DRAFT tenant with its website skeleton.

    Self-registration makes the registrant the first owner. Field onboarding
    (``make_registrant_owner=False``) leaves the tenant owner-less until a platform
    administrator assigns the verified representative (apps.onboarding)."""
    from apps.cms.provisioning import provision_tenant_cms
    from apps.identity.services import create_initial_owner

    if not registrant.is_authenticated:
        raise PermissionDenied("Registration requires a signed-in user")
    validate_tenant_slug(slug)
    with transaction.atomic():
        _lock_slug(slug)
        if _slug_taken(slug):
            raise ValidationError({"slug": "This web address is already taken."})
        tenant = Tenant(
            name=name.strip(),
            primary_slug=slug,
            locality=locality.strip(),
            state=state.strip(),
            tradition=tradition.strip(),
            default_language=default_language,
        )
        tenant.full_clean()
        tenant.save()
        with tenant_context(tenant):
            audit.record("tenant.registered", obj=tenant, actor=registrant, metadata={"slug": slug})
            provision_tenant_cms(tenant)
            if make_registrant_owner:
                create_initial_owner(tenant, registrant)
    return tenant


def _transition(tenant: Tenant, target: TenantStatus, *, actor: Any, reason: str = "") -> Tenant:
    with transaction.atomic():
        locked = _lock(tenant)
        source = TenantStatus(locked.status)
        if source not in _TRANSITIONS.get(target, frozenset()):
            raise InvalidTransition(f"Cannot move tenant from {source} to {target}")
        locked.status = target
        locked.status_reason = reason[:500]
        changed = ["status", "status_reason", "updated_at"]
        if target == S.VERIFIED and locked.verified_at is None:
            locked.verified_at = timezone.now()
            changed.append("verified_at")
        if target != S.VERIFIED and locked.publication_status == PublicationStatus.PUBLISHED:
            # A site cannot stay public once the institution is no longer verified.
            locked.publication_status = PublicationStatus.UNPUBLISHED
            changed.append("publication_status")
        locked.save(update_fields=changed)
        with tenant_context(locked):
            audit.record(
                "tenant.status_changed",
                obj=locked,
                actor=actor,
                metadata={"from": source, "to": target, "reason": reason[:200]},
            )
        if S.SUSPENDED in (source, target):
            # Capabilities change with suspension; recompute derived CMS access.
            from apps.cms.permissions import sync_all_cms_groups

            sync_all_cms_groups(locked)
    tenant.refresh_from_db()
    return tenant


# --- Tenant-initiated -------------------------------------------------------


def submit_for_verification(tenant: Tenant, *, actor: Any) -> Tenant:
    from apps.onboarding.permissions import can_manage_onboarding

    if not can_manage_onboarding(actor, tenant):
        raise PermissionDenied("Not allowed to submit this mutt for verification")
    return _transition(tenant, S.SUBMITTED, actor=actor)


def withdraw_submission(tenant: Tenant, *, actor: Any) -> Tenant:
    from apps.identity.permissions import require_capability
    from apps.identity.roles import Capability

    require_capability(actor, tenant, Capability.TENANT_MANAGE_PROFILE)
    if tenant.status != S.SUBMITTED:
        raise InvalidTransition("Only a submitted application can be withdrawn")
    return _transition(tenant, S.DRAFT, actor=actor, reason="Withdrawn by tenant")


# --- Platform-initiated -----------------------------------------------------


def _require_platform(actor: Any, capability: Any) -> None:
    from apps.identity.permissions import require_platform_capability

    require_platform_capability(actor, capability)


def start_review(tenant: Tenant, *, actor: Any) -> Tenant:
    from apps.identity.roles import PlatformCapability

    _require_platform(actor, PlatformCapability.VERIFY_TENANTS)
    return _transition(tenant, S.UNDER_REVIEW, actor=actor)


def verify(tenant: Tenant, *, actor: Any) -> Tenant:
    from apps.identity.roles import PlatformCapability

    _require_platform(actor, PlatformCapability.VERIFY_TENANTS)
    if tenant.status != S.UNDER_REVIEW:
        raise InvalidTransition("Only a tenant under review can be verified")
    return _transition(tenant, S.VERIFIED, actor=actor)


def return_to_draft(tenant: Tenant, *, actor: Any, reason: str) -> Tenant:
    from apps.identity.roles import PlatformCapability

    _require_platform(actor, PlatformCapability.VERIFY_TENANTS)
    if not reason.strip():
        raise ValidationError("A reason is required so the mutt knows what to fix")
    if tenant.status not in (S.SUBMITTED, S.UNDER_REVIEW):
        raise InvalidTransition("Only an application in review can be returned")
    return _transition(tenant, S.DRAFT, actor=actor, reason=reason)


def suspend(tenant: Tenant, *, actor: Any, reason: str) -> Tenant:
    from apps.identity.roles import PlatformCapability

    _require_platform(actor, PlatformCapability.SUSPEND_TENANTS)
    if not reason.strip():
        raise ValidationError("A reason is required to suspend a tenant")
    return _transition(tenant, S.SUSPENDED, actor=actor, reason=reason)


def reinstate(tenant: Tenant, *, actor: Any, to_status: TenantStatus) -> Tenant:
    from apps.identity.roles import PlatformCapability

    _require_platform(actor, PlatformCapability.SUSPEND_TENANTS)
    if tenant.status != S.SUSPENDED:
        raise InvalidTransition("Only a suspended tenant can be reinstated")
    if to_status not in (S.DRAFT, S.VERIFIED):
        raise InvalidTransition("Reinstate to DRAFT or VERIFIED")
    return _transition(tenant, to_status, actor=actor, reason="Reinstated")


# --- Publication (independent of verification state) ------------------------


def set_publication(tenant: Tenant, *, actor: Any, published: bool) -> Tenant:
    from apps.identity.permissions import require_capability
    from apps.identity.roles import Capability

    require_capability(actor, tenant, Capability.TENANT_PUBLISH)
    with transaction.atomic():
        locked = _lock(tenant)
        if published and locked.status != S.VERIFIED:
            raise InvalidTransition("The mutt must be verified before its site can be published")
        target = PublicationStatus.PUBLISHED if published else PublicationStatus.UNPUBLISHED
        if locked.publication_status != target:
            locked.publication_status = target
            fields = ["publication_status", "updated_at"]
            if published:
                locked.published_at = timezone.now()
                fields.append("published_at")
            locked.save(update_fields=fields)
            with tenant_context(locked):
                audit.record(
                    "tenant.publication_changed", obj=locked, actor=actor, metadata={"to": target}
                )
    tenant.refresh_from_db()
    return tenant


def change_primary_slug(tenant: Tenant, new_slug: str, *, actor: Any) -> Tenant:
    """Change the public address. The old slug becomes a permanent redirect alias."""
    from apps.identity.permissions import require_capability
    from apps.identity.roles import Capability

    require_capability(actor, tenant, Capability.TENANT_MANAGE_PROFILE)
    validate_tenant_slug(new_slug)
    with transaction.atomic():
        _lock_slug(new_slug)
        locked = _lock(tenant)
        old_slug = locked.primary_slug
        if new_slug == old_slug:
            return tenant
        if _slug_taken(new_slug, except_tenant=locked):
            raise ValidationError({"slug": "This web address is already taken."})
        # Reclaiming one of our own former slugs: it stops being an alias.
        TenantSlugAlias.objects.filter(tenant=locked, slug=new_slug).delete()
        TenantSlugAlias.objects.get_or_create(slug=old_slug, defaults={"tenant": locked})
        locked.primary_slug = new_slug
        locked.save(update_fields=["primary_slug", "updated_at"])
        with tenant_context(locked):
            from apps.cms.provisioning import sync_home_after_slug_change

            sync_home_after_slug_change(locked)
            audit.record(
                "tenant.slug_changed",
                obj=locked,
                actor=actor,
                metadata={"from": old_slug, "to": new_slug},
            )
    tenant.refresh_from_db()
    return tenant
