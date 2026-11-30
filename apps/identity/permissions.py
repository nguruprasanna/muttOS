"""Authorization checks. Always pass the Tenant explicitly – never infer it."""

from typing import Any

from django.core.exceptions import PermissionDenied

from apps.tenants.context import tenant_context
from apps.tenants.models import Tenant, TenantStatus

from .roles import (
    PLATFORM_ROLE_CAPABILITIES,
    ROLE_CAPABILITIES,
    SUSPENDED_ALLOWED,
    Capability,
    PlatformCapability,
    PlatformRole,
    Role,
)


def _active(user: Any) -> bool:
    return bool(user is not None and user.is_authenticated and user.is_active)


def tenant_roles(user: Any, tenant: Tenant) -> frozenset[Role]:
    if not _active(user):
        return frozenset()
    from .models import TenantMembership

    with tenant_context(tenant):
        roles = TenantMembership.objects.filter(user_id=user.pk, is_active=True).values_list(
            "role", flat=True
        )
        return frozenset(Role(r) for r in roles)


def capabilities_for_roles(roles: frozenset[Role], tenant: Tenant) -> frozenset[Capability]:
    caps: set[Capability] = set()
    for role in roles:
        caps |= ROLE_CAPABILITIES[role]
    if tenant.status == TenantStatus.SUSPENDED:
        caps &= SUSPENDED_ALLOWED
    return frozenset(caps)


def tenant_capabilities(user: Any, tenant: Tenant) -> frozenset[Capability]:
    return capabilities_for_roles(tenant_roles(user, tenant), tenant)


def has_capability(user: Any, tenant: Tenant, capability: Capability) -> bool:
    return capability in tenant_capabilities(user, tenant)


def require_capability(user: Any, tenant: Tenant, capability: Capability) -> None:
    if not has_capability(user, tenant, capability):
        raise PermissionDenied(capability)


def platform_capabilities(user: Any) -> frozenset[PlatformCapability]:
    if not _active(user) or not user.platform_role:
        return frozenset()
    return PLATFORM_ROLE_CAPABILITIES.get(PlatformRole(user.platform_role), frozenset())


def has_platform_capability(user: Any, capability: PlatformCapability) -> bool:
    return capability in platform_capabilities(user)


def require_platform_capability(user: Any, capability: PlatformCapability) -> None:
    if not has_platform_capability(user, capability):
        raise PermissionDenied(capability)


def user_tenants(user: Any) -> list[Tenant]:
    """The mutts where this user holds an active role (RLS lets a user read their own
    memberships in every tenant)."""
    if not _active(user):
        return []
    from apps.tenants.context import user_context

    from .models import TenantMembership

    with user_context(user.pk):
        rows = (
            TenantMembership.all_tenants.filter(user_id=user.pk, is_active=True)
            .select_related("tenant")
            .order_by("tenant__name")
        )
        seen: dict[Any, Tenant] = {}
        for m in rows:
            seen.setdefault(m.tenant_id, m.tenant)
        return list(seen.values())
