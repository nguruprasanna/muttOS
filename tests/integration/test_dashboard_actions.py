"""Tenant dashboard actions over HTTP: positive and negative authorization."""

import time

import pytest
from django.http import HttpResponse
from django.test import RequestFactory

from apps.identity.decorators import (
    AUTH_TIME_SESSION_KEY,
    platform_capability_required,
    recent_auth_required,
)
from apps.identity.roles import PlatformCapability, Role
from apps.tenants.models import PublicationStatus, Tenant, TenantStatus
from tests.factories import add_member, login, make_tenant, make_user


@pytest.fixture
def draft(db):  # type: ignore[no-untyped-def]
    return make_tenant("draft-mutt", status=TenantStatus.DRAFT, published=False)


def test_owner_submits_for_verification(client, draft) -> None:  # type: ignore[no-untyped-def]
    owner = make_user("o@draft.example.test")
    add_member(draft, owner, Role.TENANT_OWNER)
    login(client, owner)
    response = client.post("/draft-mutt/manage/submit/")
    assert response.status_code == 302 and response.url == "/draft-mutt/manage/"
    assert Tenant.objects.get(pk=draft.pk).status == TenantStatus.SUBMITTED


@pytest.mark.parametrize(
    "role", [Role.CONTENT_EDITOR, Role.SEVA_OPERATOR, Role.AUDITOR, Role.GRIEVANCE_OFFICER]
)
def test_staff_without_profile_capability_cannot_submit(client, draft, role) -> None:  # type: ignore[no-untyped-def]
    user = make_user("s@draft.example.test")
    add_member(draft, user, role)
    login(client, user)
    assert client.post("/draft-mutt/manage/submit/").status_code == 403
    assert Tenant.objects.get(pk=draft.pk).status == TenantStatus.DRAFT


def test_actions_reject_get(client, draft) -> None:  # type: ignore[no-untyped-def]
    owner = make_user("o@draft.example.test")
    add_member(draft, owner, Role.TENANT_OWNER)
    login(client, owner)
    assert client.get("/draft-mutt/manage/submit/").status_code == 405


def test_owner_hides_and_republishes_site(client, tenant_a, owner_a) -> None:  # type: ignore[no-untyped-def]
    login(client, owner_a)
    client.post("/alpha-mutt/manage/publication/", {"publish": "0"})
    assert Tenant.objects.get(pk=tenant_a.pk).publication_status == PublicationStatus.UNPUBLISHED
    client.post("/alpha-mutt/manage/publication/", {"publish": "1"})
    assert Tenant.objects.get(pk=tenant_a.pk).publication_status == PublicationStatus.PUBLISHED


def test_unverified_tenant_cannot_publish_via_http(client, draft) -> None:  # type: ignore[no-untyped-def]
    owner = make_user("o@draft.example.test")
    add_member(draft, owner, Role.TENANT_OWNER)
    login(client, owner)
    response = client.post("/draft-mutt/manage/publication/", {"publish": "1"}, follow=True)
    assert b"after verification" in response.content
    assert Tenant.objects.get(pk=draft.pk).publication_status == PublicationStatus.UNPUBLISHED


def test_content_editor_cannot_publish(client, tenant_a) -> None:  # type: ignore[no-untyped-def]
    editor = make_user("e@alpha.example.test")
    add_member(tenant_a, editor, Role.CONTENT_EDITOR)
    login(client, editor)
    assert client.post("/alpha-mutt/manage/publication/", {"publish": "0"}).status_code == 403


def test_dashboard_shows_members_and_audit_only_with_capability(client, tenant_a, owner_a) -> None:  # type: ignore[no-untyped-def]
    login(client, owner_a)
    ctx = client.get("/alpha-mutt/manage/").context
    assert ctx["memberships"] is not None and ctx["audit_events"] is not None
    editor = make_user("e@alpha.example.test")
    add_member(tenant_a, editor, Role.CONTENT_EDITOR)
    login(client, editor)
    ctx = client.get("/alpha-mutt/manage/").context
    assert "memberships" not in ctx and "audit_events" not in ctx


def _view(request):  # type: ignore[no-untyped-def]
    return HttpResponse("ok")


def test_recent_auth_required(db) -> None:  # type: ignore[no-untyped-def]
    from django.contrib.sessions.backends.db import SessionStore

    request = RequestFactory().get("/sensitive/")
    request.session = SessionStore()
    view = recent_auth_required(_view)
    assert view(request).status_code == 302  # never authenticated in this session
    request.session[AUTH_TIME_SESSION_KEY] = int(time.time()) - 3600
    assert view(request).status_code == 302  # stale
    request.session[AUTH_TIME_SESSION_KEY] = int(time.time())
    assert view(request).status_code == 200


def test_platform_capability_required(db, platform_admin) -> None:  # type: ignore[no-untyped-def]
    from django.contrib.auth.models import AnonymousUser
    from django.core.exceptions import PermissionDenied

    view = platform_capability_required(PlatformCapability.VERIFY_TENANTS)(_view)
    request = RequestFactory().get("/x/")
    request.user = AnonymousUser()
    assert view(request).status_code == 302
    request.user = make_user("nobody@example.test")
    with pytest.raises(PermissionDenied):
        view(request)
    request.user = platform_admin
    assert view(request).status_code == 200
