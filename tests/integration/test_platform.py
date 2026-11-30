"""Health checks, security headers, routing helpers, background-job tenant context."""

import pytest
from django.urls import reverse

from apps.tenants.context import get_current_tenant
from apps.tenants.routing import slug_from_host, slug_from_path, tenant_reverse
from apps.tenants.tasks import tenant_job


def test_liveness_and_readiness(client, db) -> None:  # type: ignore[no-untyped-def]
    assert client.get("/healthz/live").json() == {"status": "ok"}
    body = client.get("/healthz/ready").json()
    assert body["status"] == "ok" and body["checks"] == {"database": True, "cache": True}


def test_worker_health_reflects_heartbeat(client, db) -> None:  # type: ignore[no-untyped-def]
    from apps.core.tasks import heartbeat

    assert client.get("/healthz/worker").status_code == 503
    heartbeat.delay()
    assert client.get("/healthz/worker").status_code == 200


def test_security_headers_and_request_id(client, db) -> None:  # type: ignore[no-untyped-def]
    response = client.get("/", HTTP_X_REQUEST_ID="abcdef0123456789")
    assert "default-src 'self'" in response["Content-Security-Policy"]
    assert "frame-ancestors 'none'" in response["Content-Security-Policy"]
    assert response["X-Frame-Options"] == "DENY"
    assert response["X-Request-ID"] == "abcdef0123456789"
    # Malformed incoming ids are replaced, not echoed.
    assert client.get("/", HTTP_X_REQUEST_ID="<script>")["X-Request-ID"] != "<script>"


def test_home_lists_only_public_tenants(client, tenant_a) -> None:  # type: ignore[no-untyped-def]
    from tests.factories import make_tenant

    make_tenant("hidden-mutt", name="Hidden Sample Mutt", status="DRAFT", published=False)
    content = client.get("/").content
    assert b"Alpha Sample Mutt" in content and b"Hidden Sample Mutt" not in content


def test_home_lists_my_mutts_via_user_scoped_rls(client, tenant_a, tenant_b, owner_a) -> None:  # type: ignore[no-untyped-def]
    from tests.factories import login

    login(client, owner_a)
    response = client.get("/")
    assert response.context["my_tenants"] == [tenant_a]


@pytest.mark.parametrize(
    ("host", "slug"),
    [
        ("alpha.testserver.local", "alpha"),
        ("alpha.testserver.local:8000", "alpha"),
        ("ALPHA.testserver.local.", "alpha"),
        ("www.testserver.local", None),
        ("a.b.testserver.local", None),
        ("testserver.local", None),
        ("alpha.evil.example", None),
    ],
)
def test_slug_from_host(host, slug, settings) -> None:  # type: ignore[no-untyped-def]
    assert slug_from_host(host) == slug


def test_host_routing_can_be_disabled(settings) -> None:  # type: ignore[no-untyped-def]
    settings.TENANT_HOST_ROUTING_ENABLED = False
    assert slug_from_host("alpha.testserver.local") is None


@pytest.mark.parametrize(
    ("path", "slug"),
    [
        ("/alpha-mutt/", "alpha-mutt"),
        ("/alpha-mutt/manage/", "alpha-mutt"),
        ("/accounts/login/", None),
        ("/platform-admin/", None),
        ("/", None),
        ("/Bad/", None),
    ],
)
def test_slug_from_path(path, slug, db) -> None:  # type: ignore[no-untyped-def]
    assert slug_from_path(path) == slug


def test_tenant_reverse_both_modes(tenant_a) -> None:  # type: ignore[no-untyped-def]
    assert tenant_reverse("tenant:manage", tenant_a, "path") == "/alpha-mutt/manage/"
    assert tenant_reverse("tenant:manage", tenant_a, "host") == "/manage/"
    assert reverse("home") == "/"


def test_tenant_job_establishes_tenant_context(tenant_a) -> None:  # type: ignore[no-untyped-def]
    seen = {}

    @tenant_job
    def job(*, tenant):  # type: ignore[no-untyped-def]
        seen["ctx"] = get_current_tenant()
        seen["arg"] = tenant

    job(tenant_id=str(tenant_a.pk))
    assert seen["ctx"] == tenant_a == seen["arg"]
    assert get_current_tenant() is None


def test_host_mode_pages_link_platform_home_absolutely(client, tenant_a) -> None:  # type: ignore[no-untyped-def]
    response = client.get("/", HTTP_HOST="alpha-mutt.testserver.local")
    assert response.status_code == 200
    assert b'href="http://testserver.local/"' in response.content
