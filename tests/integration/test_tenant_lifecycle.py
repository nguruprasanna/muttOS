import pytest
from django.core.exceptions import PermissionDenied, ValidationError

from apps.audit.models import AuditEvent
from apps.identity.permissions import has_capability
from apps.identity.roles import Capability
from apps.tenants import services
from apps.tenants.context import tenant_context
from apps.tenants.models import PublicationStatus, TenantSlugAlias, TenantStatus
from tests.factories import make_tenant, make_user


@pytest.fixture
def registrant(db):  # type: ignore[no-untyped-def]
    return make_user("founder@new.example.test")


def register(registrant, slug="new-mutt"):  # type: ignore[no-untyped-def]
    return services.register_tenant(
        registrant=registrant,
        name="New Sample Mutt",
        slug=slug,
        locality="Sample town",
        state="Karnataka",
    )


def test_full_lifecycle_to_published(registrant, platform_admin) -> None:  # type: ignore[no-untyped-def]
    tenant = register(registrant)
    assert tenant.status == TenantStatus.DRAFT
    assert has_capability(registrant, tenant, Capability.TENANT_MANAGE_MEMBERS)

    services.submit_for_verification(tenant, actor=registrant)
    services.start_review(tenant, actor=platform_admin)
    services.verify(tenant, actor=platform_admin)
    services.set_publication(tenant, actor=registrant, published=True)
    assert tenant.is_public and tenant.verified_at and tenant.published_at

    with tenant_context(tenant):
        actions = list(AuditEvent.objects.order_by("timestamp").values_list("action", flat=True))
    assert actions == [
        "tenant.registered",
        "cms.provisioned",
        "membership.granted",
        "tenant.status_changed",
        "tenant.status_changed",
        "tenant.status_changed",
        "tenant.publication_changed",
    ]


def test_registration_requires_login(db) -> None:  # type: ignore[no-untyped-def]
    from django.contrib.auth.models import AnonymousUser

    with pytest.raises(PermissionDenied):
        register(AnonymousUser())


@pytest.mark.parametrize(
    "slug", ["admin", "accounts", "platform-admin", "Bad_Slug", "ab", "-lead", "double--hyphen"]
)
def test_invalid_or_reserved_slugs_rejected(registrant, slug) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(ValidationError):
        register(registrant, slug)


def test_slug_cannot_reuse_another_tenants_alias(registrant, owner_a, tenant_a) -> None:  # type: ignore[no-untyped-def]
    services.change_primary_slug(tenant_a, "alpha-renamed", actor=owner_a)
    with pytest.raises(ValidationError):
        register(registrant, "alpha-mutt")


def test_slug_change_keeps_old_slug_as_alias_and_can_be_reverted(tenant_a, owner_a) -> None:  # type: ignore[no-untyped-def]
    services.change_primary_slug(tenant_a, "alpha-two", actor=owner_a)
    assert TenantSlugAlias.objects.filter(slug="alpha-mutt", tenant=tenant_a).exists()
    services.change_primary_slug(tenant_a, "alpha-mutt", actor=owner_a)
    assert tenant_a.primary_slug == "alpha-mutt"
    assert set(TenantSlugAlias.objects.values_list("slug", flat=True)) == {"alpha-two"}


def test_tenant_cannot_verify_itself(registrant) -> None:  # type: ignore[no-untyped-def]
    tenant = register(registrant)
    services.submit_for_verification(tenant, actor=registrant)
    for fn in (services.start_review, services.verify):
        with pytest.raises(PermissionDenied):
            fn(tenant, actor=registrant)


def test_invalid_transitions_rejected(registrant, platform_admin) -> None:  # type: ignore[no-untyped-def]
    tenant = register(registrant)
    with pytest.raises(services.InvalidTransition):
        services.verify(tenant, actor=platform_admin)  # DRAFT -> VERIFIED skips review
    with pytest.raises(services.InvalidTransition):
        services.start_review(tenant, actor=platform_admin)  # not submitted


def test_publish_requires_verification(registrant) -> None:  # type: ignore[no-untyped-def]
    tenant = register(registrant)
    with pytest.raises(services.InvalidTransition):
        services.set_publication(tenant, actor=registrant, published=True)


def test_return_to_draft_requires_reason(registrant, platform_admin) -> None:  # type: ignore[no-untyped-def]
    tenant = register(registrant)
    services.submit_for_verification(tenant, actor=registrant)
    with pytest.raises(ValidationError):
        services.return_to_draft(tenant, actor=platform_admin, reason=" ")
    services.return_to_draft(tenant, actor=platform_admin, reason="Please add trust deed")
    assert tenant.status == TenantStatus.DRAFT and "trust deed" in tenant.status_reason


def test_suspension_unpublishes_and_reinstatement_does_not_republish(
    tenant_a, platform_admin
) -> None:  # type: ignore[no-untyped-def]
    services.suspend(tenant_a, actor=platform_admin, reason="Ownership dispute")
    assert tenant_a.status == TenantStatus.SUSPENDED
    assert tenant_a.publication_status == PublicationStatus.UNPUBLISHED
    services.reinstate(tenant_a, actor=platform_admin, to_status=TenantStatus.VERIFIED)
    assert tenant_a.status == TenantStatus.VERIFIED
    assert tenant_a.publication_status == PublicationStatus.UNPUBLISHED


def test_database_refuses_published_unverified_tenant(db) -> None:  # type: ignore[no-untyped-def]
    from django.db import IntegrityError, transaction

    tenant = make_tenant("raw-mutt", status=TenantStatus.DRAFT, published=False)
    tenant.publication_status = PublicationStatus.PUBLISHED
    with pytest.raises(IntegrityError), transaction.atomic():
        tenant.save()
