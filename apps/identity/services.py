"""Membership (role assignment) domain service.

Rules:
  * actor needs ``tenant.manage_members``;
  * an OWNER may grant any role; anyone else may only grant roles whose capabilities
    are a subset of their own (no privilege escalation, e.g. a manager cannot appoint a
    grievance officer or a finance approver);
  * only an OWNER may revoke an OWNER, and the last active OWNER cannot be revoked.
"""

from typing import Any

from django.core.exceptions import PermissionDenied
from django.db import transaction

from apps.audit import service as audit
from apps.tenants.context import tenant_context
from apps.tenants.models import Tenant

from .models import TenantMembership, User
from .permissions import capabilities_for_roles, require_capability, tenant_roles
from .roles import ROLE_CAPABILITIES, Capability, Role


class MembershipError(Exception):
    pass


def _may_grant(actor_roles: frozenset[Role], tenant: Tenant, role: Role) -> bool:
    if Role.TENANT_OWNER in actor_roles:
        return True
    return ROLE_CAPABILITIES[role] <= capabilities_for_roles(actor_roles, tenant)


def _sync_cms(tenant: Tenant, user: Any) -> None:
    # Website-editing access in Wagtail is derived from capabilities.
    from apps.cms.permissions import sync_cms_groups

    sync_cms_groups(tenant, user)


def create_initial_owner(tenant: Tenant, user: User) -> TenantMembership:
    """System path used only when a tenant is created. Not callable from views."""
    with tenant_context(tenant):
        membership = TenantMembership.objects.create(user=user, role=Role.TENANT_OWNER)
        audit.record(
            "membership.granted",
            obj=membership,
            actor=user,
            metadata={"role": Role.TENANT_OWNER, "user_id": str(user.pk), "initial_owner": True},
        )
        _sync_cms(tenant, user)
        return membership


def grant_role(*, actor: Any, tenant: Tenant, user: User, role: Role) -> TenantMembership:
    with tenant_context(tenant), transaction.atomic():
        require_capability(actor, tenant, Capability.TENANT_MANAGE_MEMBERS)
        if not _may_grant(tenant_roles(actor, tenant), tenant, role):
            raise PermissionDenied("Cannot grant a role with more access than your own")
        membership, created = TenantMembership.objects.select_for_update().get_or_create(
            user=user, role=role, defaults={"granted_by": actor}
        )
        if not created and membership.is_active:
            return membership
        if not created:
            membership.is_active = True
            membership.granted_by = actor
            membership.save(update_fields=["is_active", "granted_by", "updated_at"])
        audit.record(
            "membership.granted",
            obj=membership,
            actor=actor,
            metadata={"role": role, "user_id": str(user.pk)},
        )
        _sync_cms(tenant, user)
        return membership


def revoke_role(*, actor: Any, tenant: Tenant, membership: TenantMembership) -> None:
    with tenant_context(tenant), transaction.atomic():
        require_capability(actor, tenant, Capability.TENANT_MANAGE_MEMBERS)
        # Re-read under lock and inside the tenant scope: a membership object from another
        # tenant is simply not found.
        locked = TenantMembership.objects.select_for_update().filter(pk=membership.pk).first()
        if locked is None:
            raise PermissionDenied("Membership not found in this tenant")
        role = Role(locked.role)
        if not locked.is_active:
            return
        actor_roles = tenant_roles(actor, tenant)
        if role == Role.TENANT_OWNER:
            if Role.TENANT_OWNER not in actor_roles:
                raise PermissionDenied("Only an owner can remove an owner")
            owners = TenantMembership.objects.select_for_update().filter(
                role=Role.TENANT_OWNER, is_active=True
            )
            if owners.count() <= 1:
                raise MembershipError("A mutt must always have at least one owner")
        elif not _may_grant(actor_roles, tenant, role):
            raise PermissionDenied("Cannot remove a role with more access than your own")
        locked.is_active = False
        locked.save(update_fields=["is_active", "updated_at"])
        audit.record(
            "membership.revoked",
            obj=locked,
            actor=actor,
            metadata={"role": role, "user_id": str(locked.user_id)},
        )
        _sync_cms(tenant, locked.user)


def assign_owner_by_platform(*, actor: Any, tenant: Tenant, user: User) -> TenantMembership:
    """Hand a field-onboarded mutt to its verified representative (decision T2).

    Only platform verifiers, only while the mutt has no active owner, only once the
    application is under review or verified. The representative then signs in by OTP
    and finds the mutt under "Your mutts"."""
    from apps.tenants.models import TenantStatus

    from .permissions import require_platform_capability
    from .roles import PlatformCapability

    require_platform_capability(actor, PlatformCapability.VERIFY_TENANTS)
    if tenant.status not in (TenantStatus.UNDER_REVIEW, TenantStatus.VERIFIED):
        raise MembershipError("Assign the owner during review or after verification")
    with tenant_context(tenant), transaction.atomic():
        if (
            TenantMembership.objects.select_for_update()
            .filter(role=Role.TENANT_OWNER, is_active=True)
            .exists()
        ):
            raise MembershipError("This mutt already has an owner")
        membership, created = TenantMembership.objects.get_or_create(
            user=user, role=Role.TENANT_OWNER, defaults={"granted_by": actor}
        )
        if not created:
            membership.is_active = True
            membership.granted_by = actor
            membership.save(update_fields=["is_active", "granted_by", "updated_at"])
        audit.record(
            "membership.granted",
            obj=membership,
            actor=actor,
            metadata={
                "role": Role.TENANT_OWNER,
                "user_id": str(user.pk),
                "assigned_by_platform": True,
            },
        )
        _sync_cms(tenant, user)
        return membership
