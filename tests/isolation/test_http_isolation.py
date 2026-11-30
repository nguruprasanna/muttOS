"""Tenant isolation through the HTTP layer, in both path and host addressing modes."""

import pytest

from apps.identity.roles import Role
from apps.tenants.models import PublicationStatus, Tenant, TenantStatus
from tests.factories import add_member, login, make_tenant, make_user

HOST_SUFFIX = ".testserver.local"


def test_member_reaches_own_dashboard_but_not_another_tenants(
    client, tenant_a, tenant_b, owner_a
) -> None:  # type: ignore[no-untyped-def]
    login(client, owner_a)
    assert client.get("/alpha-mutt/manage/").status_code == 200
    assert client.get("/beta-mutt/manage/").status_code == 403


def test_host_mode_enforces_the_same_boundary(client, tenant_a, tenant_b, owner_a) -> None:  # type: ignore[no-untyped-def]
    login(client, owner_a)
    assert client.get("/manage/", HTTP_HOST="alpha-mutt" + HOST_SUFFIX).status_code == 200
    assert client.get("/manage/", HTTP_HOST="beta-mutt" + HOST_SUFFIX).status_code == 403


def test_host_and_path_cannot_be_mixed_to_cross_tenants(
    client, tenant_a, tenant_b, owner_a
) -> None:  # type: ignore[no-untyped-def]
    login(client, owner_a)
    # Host says beta; a path naming alpha must not resolve to alpha's dashboard.
    response = client.get("/alpha-mutt/manage/", HTTP_HOST="beta-mutt" + HOST_SUFFIX)
    assert response.status_code == 404


def test_other_tenant_cannot_change_publication(client, tenant_a, tenant_b, owner_a) -> None:  # type: ignore[no-untyped-def]
    login(client, owner_a)
    response = client.post("/beta-mutt/manage/publication/", {"publish": "0"})
    assert response.status_code == 403
    assert Tenant.objects.get(pk=tenant_b.pk).publication_status == PublicationStatus.PUBLISHED


def test_anonymous_is_sent_to_login_for_dashboard(client, tenant_a) -> None:  # type: ignore[no-untyped-def]
    response = client.get("/alpha-mutt/manage/")
    assert response.status_code == 302
    assert response.url.startswith("/accounts/login/?next=/alpha-mutt/manage/")


def test_membership_in_inactive_role_grants_nothing(client, tenant_a) -> None:  # type: ignore[no-untyped-def]
    user = make_user("former@alpha.example.test")
    add_member(tenant_a, user, Role.TENANT_MANAGER, active=False)
    login(client, user)
    assert client.get("/alpha-mutt/manage/").status_code == 403


def test_unpublished_site_hidden_from_public_and_other_tenants(client, owner_b) -> None:  # type: ignore[no-untyped-def]
    draft = make_tenant("draft-mutt", status=TenantStatus.DRAFT, published=False)
    assert client.get("/draft-mutt/").status_code == 404
    login(client, owner_b)
    assert client.get("/draft-mutt/").status_code == 404
    insider = make_user("editor@draft.example.test")
    add_member(draft, insider, Role.CONTENT_EDITOR)
    login(client, insider)
    response = client.get("/draft-mutt/")
    assert response.status_code == 200
    assert b"Preview" in response.content


def test_published_site_is_public(client, tenant_a) -> None:  # type: ignore[no-untyped-def]
    response = client.get("/alpha-mutt/")
    assert response.status_code == 200
    assert b"Alpha Sample Mutt" in response.content


def test_unknown_tenant_is_404_in_both_modes(client, db) -> None:  # type: ignore[no-untyped-def]
    assert client.get("/no-such-mutt/").status_code == 404
    assert client.get("/", HTTP_HOST="no-such-mutt" + HOST_SUFFIX).status_code == 404


def test_platform_routes_are_never_treated_as_tenants(client, db) -> None:  # type: ignore[no-untyped-def]
    assert client.get("/accounts/login/").status_code == 200
    assert client.get("/healthz/live").status_code == 200


@pytest.mark.parametrize("path", ["/alpha-mutt/", "/alpha-mutt/manage/?x=1"])
def test_old_slug_redirects_permanently_to_new_slug(client, tenant_a, owner_a, path) -> None:  # type: ignore[no-untyped-def]
    from apps.tenants.services import change_primary_slug

    change_primary_slug(tenant_a, "alpha-new", actor=owner_a)
    response = client.get(path)
    assert response.status_code == 301
    assert response.url == path.replace("alpha-mutt", "alpha-new")
