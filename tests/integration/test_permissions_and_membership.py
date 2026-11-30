import pytest
from django.core.exceptions import PermissionDenied

from apps.identity import services
from apps.identity.models import TenantMembership
from apps.identity.permissions import (
    has_capability,
    has_platform_capability,
    tenant_capabilities,
)
from apps.identity.roles import (
    ROLE_CAPABILITIES,
    SUSPENDED_ALLOWED,
    Capability,
    PlatformCapability,
    PlatformRole,
    Role,
)
from apps.tenants.context import tenant_context
from apps.tenants.models import TenantStatus
from tests.factories import add_member, make_user


@pytest.mark.parametrize("role", list(Role))
def test_member_gets_exactly_their_roles_capabilities_in_their_tenant_only(
    role, tenant_a, tenant_b
) -> None:  # type: ignore[no-untyped-def]
    user = make_user(f"{role.lower()}@alpha.example.test")
    add_member(tenant_a, user, role)
    assert tenant_capabilities(user, tenant_a) == ROLE_CAPABILITIES[role]
    assert tenant_capabilities(user, tenant_b) == frozenset()


def test_multiple_roles_combine(tenant_a) -> None:  # type: ignore[no-untyped-def]
    user = make_user("multi@alpha.example.test")
    add_member(tenant_a, user, Role.CONTENT_EDITOR)
    add_member(tenant_a, user, Role.SEVA_OPERATOR)
    caps = tenant_capabilities(user, tenant_a)
    assert Capability.CONTENT_EDIT in caps and Capability.SEVA_OPERATE in caps
    assert Capability.FINANCE_VIEW not in caps


def test_anonymous_and_inactive_users_have_no_capabilities(tenant_a, owner_a) -> None:  # type: ignore[no-untyped-def]
    from django.contrib.auth.models import AnonymousUser

    assert tenant_capabilities(AnonymousUser(), tenant_a) == frozenset()
    owner_a.is_active = False
    owner_a.save()
    assert tenant_capabilities(owner_a, tenant_a) == frozenset()


def test_platform_admin_has_no_implicit_tenant_access(tenant_a, platform_admin) -> None:  # type: ignore[no-untyped-def]
    assert tenant_capabilities(platform_admin, tenant_a) == frozenset()
    assert has_platform_capability(platform_admin, PlatformCapability.VERIFY_TENANTS)


def test_field_volunteer_platform_role_is_narrow(db) -> None:  # type: ignore[no-untyped-def]
    volunteer = make_user("field@platform.example.test", platform_role=PlatformRole.FIELD_VOLUNTEER)
    assert has_platform_capability(volunteer, PlatformCapability.FIELD_ONBOARD)
    assert not has_platform_capability(volunteer, PlatformCapability.VERIFY_TENANTS)


def test_suspended_tenant_staff_keep_read_only_access(tenant_a, owner_a) -> None:  # type: ignore[no-untyped-def]
    tenant_a.status = TenantStatus.SUSPENDED
    tenant_a.publication_status = "UNPUBLISHED"
    tenant_a.save()
    caps = tenant_capabilities(owner_a, tenant_a)
    assert caps <= SUSPENDED_ALLOWED
    assert not has_capability(owner_a, tenant_a, Capability.TENANT_PUBLISH)


# --- Membership service -------------------------------------------------------------------


def test_owner_can_grant_any_role_including_grievance_officer(tenant_a, owner_a) -> None:  # type: ignore[no-untyped-def]
    target = make_user("go@alpha.example.test")
    services.grant_role(actor=owner_a, tenant=tenant_a, user=target, role=Role.GRIEVANCE_OFFICER)
    assert has_capability(target, tenant_a, Capability.GRIEVANCE_VIEW)


def test_manager_can_grant_lesser_roles(tenant_a) -> None:  # type: ignore[no-untyped-def]
    manager = make_user("mgr@alpha.example.test")
    add_member(tenant_a, manager, Role.TENANT_MANAGER)
    target = make_user("editor@alpha.example.test")
    services.grant_role(actor=manager, tenant=tenant_a, user=target, role=Role.CONTENT_EDITOR)
    assert has_capability(target, tenant_a, Capability.CONTENT_EDIT)


@pytest.mark.parametrize("role", [Role.TENANT_OWNER, Role.GRIEVANCE_OFFICER, Role.FINANCE_APPROVER])
def test_manager_cannot_escalate(role, tenant_a) -> None:  # type: ignore[no-untyped-def]
    manager = make_user("mgr@alpha.example.test")
    add_member(tenant_a, manager, Role.TENANT_MANAGER)
    with pytest.raises(PermissionDenied):
        services.grant_role(actor=manager, tenant=tenant_a, user=manager, role=role)


@pytest.mark.parametrize(
    "role", [r for r in Role if r not in (Role.TENANT_OWNER, Role.TENANT_MANAGER)]
)
def test_non_managers_cannot_grant_anything(role, tenant_a) -> None:  # type: ignore[no-untyped-def]
    actor = make_user("actor@alpha.example.test")
    add_member(tenant_a, actor, role)
    with pytest.raises(PermissionDenied):
        services.grant_role(
            actor=actor, tenant=tenant_a, user=make_user("x@example.test"), role=Role.CONTENT_EDITOR
        )


def test_owner_of_one_tenant_cannot_grant_in_another(tenant_a, tenant_b, owner_a) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(PermissionDenied):
        services.grant_role(actor=owner_a, tenant=tenant_b, user=owner_a, role=Role.TENANT_OWNER)


def test_last_owner_cannot_be_removed(tenant_a, owner_a) -> None:  # type: ignore[no-untyped-def]
    with tenant_context(tenant_a):
        membership = TenantMembership.objects.get(user=owner_a)
    with pytest.raises(services.MembershipError):
        services.revoke_role(actor=owner_a, tenant=tenant_a, membership=membership)


def test_owner_can_remove_another_owner(tenant_a, owner_a) -> None:  # type: ignore[no-untyped-def]
    second = make_user("owner2@alpha.example.test")
    m = services.grant_role(actor=owner_a, tenant=tenant_a, user=second, role=Role.TENANT_OWNER)
    services.revoke_role(actor=owner_a, tenant=tenant_a, membership=m)
    assert not has_capability(second, tenant_a, Capability.TENANT_VIEW_DASHBOARD)


def test_manager_cannot_remove_owner(tenant_a, owner_a) -> None:  # type: ignore[no-untyped-def]
    manager = make_user("mgr@alpha.example.test")
    add_member(tenant_a, manager, Role.TENANT_MANAGER)
    with tenant_context(tenant_a):
        membership = TenantMembership.objects.get(user=owner_a)
    with pytest.raises(PermissionDenied):
        services.revoke_role(actor=manager, tenant=tenant_a, membership=membership)


def test_cannot_revoke_membership_of_another_tenant(tenant_a, tenant_b, owner_a, owner_b) -> None:  # type: ignore[no-untyped-def]
    with tenant_context(tenant_b):
        foreign = TenantMembership.objects.get(user=owner_b)
    with pytest.raises(PermissionDenied):
        services.revoke_role(actor=owner_a, tenant=tenant_a, membership=foreign)
    assert has_capability(owner_b, tenant_b, Capability.TENANT_VIEW_DASHBOARD)


def test_grants_and_revocations_are_audited(tenant_a, owner_a) -> None:  # type: ignore[no-untyped-def]
    from apps.audit.models import AuditEvent

    target = make_user("ed@alpha.example.test")
    m = services.grant_role(actor=owner_a, tenant=tenant_a, user=target, role=Role.CONTENT_EDITOR)
    services.revoke_role(actor=owner_a, tenant=tenant_a, membership=m)
    with tenant_context(tenant_a):
        actions = list(
            AuditEvent.objects.filter(object_id=str(m.pk))
            .order_by("timestamp")
            .values_list("action", "actor_id")
        )
    assert actions == [
        ("membership.granted", str(owner_a.pk)),
        ("membership.revoked", str(owner_a.pk)),
    ]
