"""Connect a tenant to the FAKE Google Drive through the real OAuth flow."""

from typing import Any
from urllib.parse import parse_qs, urlsplit

from django.conf import settings

from apps.integrations.fake_google import FakeGoogle
from apps.integrations.models import IntegrationAccount


def fake_google() -> FakeGoogle:
    return FakeGoogle.from_settings()


def connect_drive(client: Any, tenant: Any, *, email: str = "mutt-drive@example.test") -> Any:
    """Owner must already be logged in on `client` (recently)."""
    from apps.tenants.routing import tenant_reverse

    response = client.post(tenant_reverse("tenant:google_connect", tenant))
    assert response.status_code == 302, response
    auth = urlsplit(response.url)
    params = {k: v[0] for k, v in parse_qs(auth.query).items()}
    code = fake_google().issue_code(
        code_challenge=params["code_challenge"],
        scope=params["scope"],
        email=email,
        redirect_uri=settings.GOOGLE_OAUTH_REDIRECT_URI,
    )
    callback = urlsplit(settings.GOOGLE_OAUTH_REDIRECT_URI).path
    response = client.get(callback, {"code": code, "state": params["state"]})
    assert response.status_code == 302, response
    from apps.tenants.context import tenant_context

    with tenant_context(tenant):
        return IntegrationAccount.objects.get()
