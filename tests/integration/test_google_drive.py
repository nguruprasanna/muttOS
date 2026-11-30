"""Google Drive connection: OAuth security (gate 8), revoked access (gate 9), quota,
rate limits, duplicates, token encryption, mirroring of website media."""

import time
from urllib.parse import parse_qs, urlsplit

import pytest
from django.conf import settings
from django.core.files.base import ContentFile

from apps.audit.models import AuditEvent
from apps.core.crypto import DecryptionError, decrypt
from apps.documents import services as docs
from apps.documents.backends.base import StorageQuotaExceeded, StorageUnavailable
from apps.documents.models import FileStatus, StorageKind, StoredFile
from apps.identity import services as membership
from apps.identity.roles import Role
from apps.integrations import services as integrations
from apps.integrations.models import IntegrationAccount, IntegrationStatus
from apps.tenants.context import tenant_context
from tests.drive_helpers import connect_drive, fake_google
from tests.factories import login, make_cms_tenant, make_user, tiny_png

CALLBACK = urlsplit(settings.GOOGLE_OAUTH_REDIRECT_URI).path
PDF = b"%PDF-1.4 sample"


@pytest.fixture
def mutt(client, db):  # type: ignore[no-untyped-def]
    tenant, owner = make_cms_tenant(
        "drive-mutt", name="Drive Mutt", owner_email="o@dm.example.test"
    )
    login(client, owner)
    return tenant, owner


def _start(client, tenant):  # type: ignore[no-untyped-def]
    response = client.post(f"/{tenant.primary_slug}/manage/integrations/google/connect/")
    params = {k: v[0] for k, v in parse_qs(urlsplit(response.url).query).items()}
    return response, params


def _code(params, scope=None):  # type: ignore[no-untyped-def]
    return fake_google().issue_code(
        code_challenge=params["code_challenge"],
        scope=scope or params["scope"],
        email="m@example.test",
        redirect_uri=settings.GOOGLE_OAUTH_REDIRECT_URI,
    )


# --- OAuth flow ----------------------------------------------------------------------------


def test_connect_flow_uses_pkce_offline_and_minimal_scope(client, mutt) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    _, params = _start(client, tenant)
    assert params["code_challenge_method"] == "S256" and params["access_type"] == "offline"
    assert params["scope"].split() == settings.GOOGLE_OAUTH_SCOPES
    assert "auth/drive " not in params["scope"] + " "  # never full Drive access
    account = connect_drive(client, tenant)
    assert account.status == IntegrationStatus.CONNECTED
    assert account.account_email == "mutt-drive@example.test"
    assert account.root_folder_id  # root folder created in the mutt's Drive


@pytest.mark.parametrize("attack", ["missing", "wrong", "replay", "expired", "other_user"])
def test_oauth_state_attacks_rejected(client, mutt, attack) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    _, params = _start(client, tenant)
    code = _code(params)
    state = params["state"]
    if attack == "missing":
        state = ""
    elif attack == "wrong":
        state = "attacker-controlled"
    elif attack == "replay":
        client.get(CALLBACK, {"code": code, "state": state})  # legit use consumes the state
        code = _code(params)
    elif attack == "expired":
        session = client.session
        session[integrations.SESSION_KEY]["created"] = time.time() - 3600
        session.save()
    elif attack == "other_user":
        login(client, make_user("intruder@example.test"))
    response = client.get(CALLBACK, {"code": code, "state": state}, follow=True)
    assert response.status_code == 200
    with tenant_context(tenant):
        connected = IntegrationAccount.objects.filter(status=IntegrationStatus.CONNECTED).count()
    assert connected == (1 if attack == "replay" else 0)
    if attack != "replay":
        assert "expired or is not valid" in response.content.decode()


def test_stolen_code_without_our_pkce_verifier_is_useless(client, mutt) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    _, params = _start(client, tenant)
    code = fake_google().issue_code(
        code_challenge="attacker-challenge",
        scope=params["scope"],
        email="x@example.test",
        redirect_uri=settings.GOOGLE_OAUTH_REDIRECT_URI,
    )
    response = client.get(CALLBACK, {"code": code, "state": params["state"]}, follow=True)
    assert "could not be connected" in response.content.decode()
    assert integrations.connected_account(tenant) is None


def test_denied_consent_and_missing_scope(client, mutt) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    _, params = _start(client, tenant)
    response = client.get(
        CALLBACK, {"error": "access_denied", "state": params["state"]}, follow=True
    )
    assert "not allowed" in response.content.decode()
    _, params = _start(client, tenant)
    code = _code(params, scope="openid email")  # user unticked Drive
    response = client.get(CALLBACK, {"code": code, "state": params["state"]}, follow=True)
    assert "allow access to files" in response.content.decode()
    assert integrations.connected_account(tenant) is None


@pytest.mark.parametrize("role", [Role.TENANT_MANAGER, Role.CONTENT_EDITOR, Role.AUDITOR])
def test_only_owners_manage_integrations(client, mutt, role) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    user = make_user(f"{role.lower()}@dm.example.test")
    membership.grant_role(actor=owner, tenant=tenant, user=user, role=role)
    login(client, user)
    assert client.get("/drive-mutt/manage/integrations/").status_code == 403
    assert client.post("/drive-mutt/manage/integrations/google/connect/").status_code == 403


def test_connect_requires_recent_sign_in(client, mutt) -> None:  # type: ignore[no-untyped-def]
    from apps.identity.decorators import AUTH_TIME_SESSION_KEY

    tenant, owner = mutt
    session = client.session
    session[AUTH_TIME_SESSION_KEY] = int(time.time()) - 3600  # signed in an hour ago
    session.save()
    response = client.post("/drive-mutt/manage/integrations/google/connect/")
    assert response.status_code == 302 and response.url.startswith("/accounts/login/")


def test_tokens_encrypted_and_bound_to_tenant(client, mutt) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    account = connect_drive(client, tenant)
    raw = bytes(account.refresh_token_enc)
    assert b"fake-rt-" not in raw
    assert decrypt(raw, context=f"tenant:{tenant.pk}:google:refresh").startswith("fake-rt-")
    with pytest.raises(DecryptionError):
        decrypt(raw, context="tenant:00000000-0000-0000-0000-000000000000:google:refresh")
    with tenant_context(tenant):
        events = list(
            AuditEvent.objects.filter(action="integration.connected").values_list(
                "safe_metadata", flat=True
            )
        )
    assert events and "fake-rt" not in str(events) and "mutt-drive@" not in str(events)


def test_disconnect_revokes_at_google_and_wipes_tokens(client, mutt) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    connect_drive(client, tenant)
    client.post("/drive-mutt/manage/integrations/google/disconnect/")
    account = integrations.get_account(tenant)
    assert account.status == IntegrationStatus.DISCONNECTED and account.refresh_token_enc is None
    grants = fake_google()._load()["grants"]
    assert all(g["revoked"] for g in grants.values())
    stored = docs.store_file(
        tenant=tenant,
        folder_key="documents",
        name="a.pdf",
        content=PDF,
        mime_type="application/pdf",
    )
    assert stored.backend == StorageKind.LOCAL  # deliberate disconnect → platform storage


# --- Failure handling ------------------------------------------------------------------------


def test_revoked_google_access_fails_gracefully(client, mutt) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    connect_drive(client, tenant)
    fake_google().revoke_all()  # user removed access in their Google account
    with tenant_context(tenant):  # force a token refresh on next use
        IntegrationAccount.objects.update(access_token_expires_at=None)
    response = client.post(
        "/drive-mutt/manage/files/",
        {"folder": "documents", "file": ContentFile(PDF, name="deed.pdf")},
        follow=True,
    )
    assert response.status_code == 200
    assert "connection is not working" in response.content.decode()
    account = integrations.get_account(tenant)
    assert account.status == IntegrationStatus.REVOKED and account.refresh_token_enc is None
    with tenant_context(tenant):
        failed = StoredFile.objects.get()
        assert failed.status == FileStatus.FAILED and failed.error_code == "storage_unavailable"
        assert AuditEvent.objects.filter(action="integration.access_lost").exists()
    # New uploads are refused (not silently moved elsewhere) until reconnected.
    with pytest.raises(StorageUnavailable):
        docs.store_file(
            tenant=tenant,
            folder_key="documents",
            name="b.pdf",
            content=PDF,
            mime_type="application/pdf",
        )
    page = client.get("/drive-mutt/manage/integrations/").content.decode()
    assert "We lost access" in page
    connect_drive(client, tenant)  # reconnecting restores service
    assert (
        docs.store_file(
            tenant=tenant,
            folder_key="documents",
            name="b.pdf",
            content=PDF,
            mime_type="application/pdf",
        ).status
        == FileStatus.STORED
    )


def test_quota_exceeded_is_reported_not_retried(client, mutt) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    connect_drive(client, tenant)
    fake_google().set_quota_exceeded(True)
    with pytest.raises(StorageQuotaExceeded):
        docs.store_file(
            tenant=tenant,
            folder_key="documents",
            name="a.pdf",
            content=PDF,
            mime_type="application/pdf",
        )
    with tenant_context(tenant):
        assert StoredFile.objects.get().error_code == "storage_quota_exceeded"
    assert integrations.connected_account(tenant) is not None  # still connected


def test_rate_limits_are_retried_with_backoff(client, mutt, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from apps.integrations import google

    delays: list[float] = []
    monkeypatch.setattr(google, "sleep", delays.append)
    tenant, _ = mutt
    connect_drive(client, tenant)
    fake_google().fail_next(3, status=429)
    stored = docs.store_file(
        tenant=tenant,
        folder_key="documents",
        name="a.pdf",
        content=PDF,
        mime_type="application/pdf",
    )
    assert stored.status == FileStatus.STORED
    assert len(delays) == 3 and delays[0] < delays[1] < delays[2]  # exponential


def test_persistent_rate_limit_gives_temporary_error(client, mutt) -> None:  # type: ignore[no-untyped-def]
    from apps.documents.backends.base import StorageTemporaryError

    tenant, _ = mutt
    connect_drive(client, tenant)
    fake_google().fail_next(50, status=503, reason="backendError")
    with pytest.raises(StorageTemporaryError):
        docs.store_file(
            tenant=tenant,
            folder_key="documents",
            name="a.pdf",
            content=PDF,
            mime_type="application/pdf",
        )


def test_duplicate_upload_stores_once(client, mutt) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    connect_drive(client, tenant)
    first = docs.store_file(
        tenant=tenant,
        folder_key="documents",
        name="a.pdf",
        content=PDF,
        mime_type="application/pdf",
    )
    second = docs.store_file(
        tenant=tenant,
        folder_key="documents",
        name="a-copy.pdf",
        content=PDF,
        mime_type="application/pdf",
    )
    assert first.pk == second.pk
    uploaded = [f for f in fake_google().files().values() if f["mimeType"] == "application/pdf"]
    assert len(uploaded) == 1


def test_folder_deleted_in_drive_is_recreated(client, mutt) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    account = connect_drive(client, tenant)
    docs.store_file(
        tenant=tenant,
        folder_key="documents",
        name="a.pdf",
        content=PDF,
        mime_type="application/pdf",
    )
    fake = fake_google()

    def drop(state):  # type: ignore[no-untyped-def]
        state["files"].pop(account.root_folder_id, None)
        for folder_id in account.folder_ids.values():
            state["files"].pop(folder_id, None)

    with tenant_context(tenant):
        account.refresh_from_db()
    fake._mutate(drop)
    stored = docs.store_file(
        tenant=tenant,
        folder_key="documents",
        name="b.pdf",
        content=b"%PDF-other",
        mime_type="application/pdf",
    )
    assert stored.status == FileStatus.STORED


# --- Website media mirroring -----------------------------------------------------------------


def test_website_photos_are_copied_to_drive_gallery(client, mutt) -> None:  # type: ignore[no-untyped-def]
    from apps.cms.models import TenantImage, TenantSite

    tenant, _ = mutt
    connect_drive(client, tenant)
    site = TenantSite.objects.get(tenant=tenant)
    from django.db import connection

    image = TenantImage.objects.create(
        title="Rathotsava",
        collection=site.collection,
        file=ContentFile(tiny_png(), name="ratha.png"),
        width=1,
        height=1,
    )
    for _sp, callback, _robust in list(connection.run_on_commit):
        callback()
    with tenant_context(tenant):
        copy = StoredFile.objects.get(owner_type="cms.tenantimage", owner_id=str(image.pk))
    assert copy.status == FileStatus.STORED and copy.backend == StorageKind.GDRIVE
    assert copy.folder_path.startswith("Gallery/")


def test_no_mirroring_without_drive(client, mutt) -> None:  # type: ignore[no-untyped-def]
    from django.db import connection

    from apps.cms.models import TenantImage, TenantSite

    tenant, _ = mutt
    site = TenantSite.objects.get(tenant=tenant)
    TenantImage.objects.create(
        title="x",
        collection=site.collection,
        file=ContentFile(tiny_png(), name="x.png"),
        width=1,
        height=1,
    )
    assert not connection.run_on_commit


def test_mirror_task_retries_with_backoff_then_gives_up(client, mutt) -> None:  # type: ignore[no-untyped-def]
    from celery.exceptions import Retry

    from apps.cms.models import TenantImage, TenantSite
    from apps.documents.tasks import MAX_RETRIES, mirror_media, retry_countdown

    tenant, _ = mutt
    connect_drive(client, tenant)
    site = TenantSite.objects.get(tenant=tenant)
    image = TenantImage.objects.create(
        title="x",
        collection=site.collection,
        file=ContentFile(tiny_png(), name="x.png"),
        width=1,
        height=1,
    )
    kwargs = {"tenant_id": str(tenant.pk), "kind": "image", "object_id": image.pk}
    fake_google().fail_next(1000, status=503, reason="backendError")

    # A temporary failure schedules a retry with an exponential countdown…
    with pytest.raises(Retry) as retry:
        mirror_media.apply(kwargs=kwargs, retries=1)
    assert retry.value.when == retry_countdown(1) == 60
    assert retry_countdown(MAX_RETRIES) < retry_countdown(50) == 3600  # bounded

    # …and on the last allowed attempt the task stops instead of retrying forever.
    result = mirror_media.apply(kwargs=kwargs, retries=MAX_RETRIES)
    assert result.get() == "failed"
    with tenant_context(tenant):
        copy = StoredFile.objects.get(owner_id=str(image.pk))
    assert copy.status == FileStatus.FAILED and copy.error_code == "storage_temporary"
    assert copy.attempts == 2  # one row, reused across attempts – no duplicates


def test_mirror_task_stops_immediately_on_permanent_errors(client, mutt) -> None:  # type: ignore[no-untyped-def]
    from apps.cms.models import TenantImage, TenantSite
    from apps.documents.tasks import mirror_media

    tenant, _ = mutt
    connect_drive(client, tenant)
    site = TenantSite.objects.get(tenant=tenant)
    image = TenantImage.objects.create(
        title="y",
        collection=site.collection,
        file=ContentFile(tiny_png(), name="y.png"),
        width=1,
        height=1,
    )
    fake_google().set_quota_exceeded(True)
    result = mirror_media.apply(
        kwargs={"tenant_id": str(tenant.pk), "kind": "image", "object_id": image.pk}
    )
    assert result.get() == "failed"
    with tenant_context(tenant):
        copy = StoredFile.objects.get(owner_id=str(image.pk))
    assert copy.attempts == 1 and copy.error_code == "storage_quota_exceeded"


def test_periodic_health_check_detects_revoked_access(client, mutt) -> None:  # type: ignore[no-untyped-def]
    from apps.integrations.tasks import check_all_drive_connections

    tenant, _ = mutt
    connect_drive(client, tenant)
    response = client.post("/drive-mutt/manage/integrations/google/check/", follow=True)
    assert "Google Drive is working." in response.content.decode()
    assert check_all_drive_connections() == 1
    assert integrations.get_account(tenant).last_checked_at is not None

    fake_google().revoke_all()
    with tenant_context(tenant):
        IntegrationAccount.objects.update(access_token_expires_at=None)
    check_all_drive_connections()
    assert integrations.get_account(tenant).status == IntegrationStatus.REVOKED
    assert check_all_drive_connections() == 0  # revoked accounts are no longer polled
    response = client.post("/drive-mutt/manage/integrations/google/check/", follow=True)
    assert "not working" in response.content.decode()
