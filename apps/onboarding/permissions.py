"""Who may work on a mutt's onboarding data.

* Mutt staff with ``tenant.manage_profile`` (owner, manager).
* The field volunteer who onboarded the mutt – only while it is still a DRAFT and no
  owner has been assigned. Once the verified representative takes over, the
  volunteer's access ends automatically.
* Platform verifiers (``platform.verify_tenants``) may READ for review purposes; every
  such access is audited (decision T1: scoped, audited access for verification only).
"""

from typing import Any

from apps.identity.permissions import has_capability, has_platform_capability
from apps.identity.roles import Capability, PlatformCapability, Role
from apps.tenants.context import tenant_context
from apps.tenants.models import Tenant, TenantStatus


def field_volunteer_can_manage(user: Any, tenant: Tenant) -> bool:
    if not has_platform_capability(user, PlatformCapability.FIELD_ONBOARD):
        return False
    if tenant.status != TenantStatus.DRAFT:
        return False
    from apps.identity.models import TenantMembership

    from .models import FieldAssignment

    if not FieldAssignment.objects.filter(tenant=tenant, volunteer_id=user.pk).exists():
        return False
    with tenant_context(tenant):
        has_owner = TenantMembership.objects.filter(role=Role.TENANT_OWNER, is_active=True).exists()
    return not has_owner


def can_manage_onboarding(user: Any, tenant: Tenant) -> bool:
    return has_capability(user, tenant, Capability.TENANT_MANAGE_PROFILE) or (
        field_volunteer_can_manage(user, tenant)
    )


def can_review(user: Any) -> bool:
    return has_platform_capability(user, PlatformCapability.VERIFY_TENANTS)
