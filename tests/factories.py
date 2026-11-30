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


def login(client: Any, user: User, *, recent: bool = True) -> None:
    """Sign in; `recent` marks the session as freshly authenticated (step-up checks)."""
    import time

    from apps.identity.decorators import AUTH_TIME_SESSION_KEY

    client.force_login(user, backend="django.contrib.auth.backends.ModelBackend")
    if recent:
        session = client.session
        session[AUTH_TIME_SESSION_KEY] = int(time.time())
        session.save()


def make_cms_tenant(
    slug: str,
    *,
    name: str,
    owner_email: str,
    admin: User | None = None,
    publish: bool = True,
    language: str = "en",
) -> tuple[Tenant, User]:
    """A tenant created the real way: registration provisions its Wagtail site."""
    from apps.onboarding import services as onboarding
    from apps.tenants import services as lifecycle

    owner = make_user(owner_email)
    tenant = onboarding.register_self(
        user=owner,
        data={
            "name": name,
            "slug": slug,
            "locality": "Sample town",
            "state": "Karnataka",
            "default_language": language,
            "representative_name": "Sample Rep",
            "contact_email": owner_email,
        },
    )
    if publish:
        admin = (
            admin
            or User.objects.filter(platform_role="PLATFORM_ADMIN").first()
            or make_user(f"admin-{slug}@platform.example.test", platform_role="PLATFORM_ADMIN")
        )
        lifecycle.submit_for_verification(tenant, actor=owner)
        lifecycle.start_review(tenant, actor=admin)
        lifecycle.verify(tenant, actor=admin)
        lifecycle.set_publication(tenant, actor=owner, published=True)
    tenant.refresh_from_db()
    return tenant, owner


def tiny_png() -> bytes:
    import base64

    return base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
    )
