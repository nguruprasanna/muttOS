"""Minimal, explicit test data builders (fictional data only)."""

from typing import Any

from apps.identity.models import TenantMembership, User
from apps.identity.roles import Role
from apps.tenants.context import tenant_context
from apps.tenants.models import PublicationStatus, Tenant, TenantStatus


def make_user(email: str | None = None, phone: str | None = None, **extra: Any) -> User:
    return User.objects.create_user(email=email, phone=phone, **extra)


def make_tenant(
    slug: str,
    *,
    name: str | None = None,
    status: str = TenantStatus.VERIFIED,
    published: bool = True,
) -> Tenant:
    return Tenant.objects.create(
        name=name or slug.replace("-", " ").title(),
        primary_slug=slug,
        locality="Sample locality",
        state="Karnataka",
        status=status,
        publication_status=(
            PublicationStatus.PUBLISHED
            if published and status == TenantStatus.VERIFIED
            else PublicationStatus.UNPUBLISHED
        ),
    )


def add_member(tenant: Tenant, user: User, role: Role, *, active: bool = True) -> TenantMembership:
    with tenant_context(tenant):
        return TenantMembership.objects.create(user=user, role=role, is_active=active)


def login(client: Any, user: User) -> None:
    client.force_login(user, backend="django.contrib.auth.backends.ModelBackend")
