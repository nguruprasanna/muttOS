"""Connecting a mutt's Google Drive.

Security properties of the OAuth flow (blueprint gate 8):
  * `state` is 256-bit random, stored server-side in the session, SINGLE USE, bound to
    the user AND tenant that started the flow, and expires after 10 minutes;
  * PKCE (S256) – a stolen authorization code is useless without our verifier;
  * only users with `integration.manage` (owners) on that tenant may connect/disconnect,
    checked both when starting and when completing;
  * the granted scope must include drive.file, and a refresh token must be issued;
  * tokens are encrypted at rest and bound to the tenant (apps.core.crypto).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import time
from datetime import timedelta
from typing import Any

from django.conf import settings
from django.http import HttpRequest
from django.utils import timezone

from apps.audit import service as audit
from apps.core.crypto import decrypt, encrypt
from apps.identity.permissions import require_capability
from apps.identity.roles import Capability
from apps.tenants.context import tenant_context
from apps.tenants.models import Tenant

from . import google
from .models import IntegrationAccount, IntegrationStatus, Provider

SESSION_KEY = "muttos_google_oauth"
STATE_MAX_AGE_SECONDS = 600


class OAuthError(Exception):
    user_message = "Google Drive could not be connected. Please try again."


class OAuthStateError(OAuthError):
    user_message = "This connection link has expired or is not valid. Please start again."


class OAuthDenied(OAuthError):
    user_message = "Google Drive was not connected because access was not allowed."


class OAuthScopeError(OAuthError):
    user_message = "Please allow access to files in Google Drive to connect it."


def drive_enabled() -> bool:
    return settings.GOOGLE_DRIVE_MODE in ("fake", "live")


def _context(account_or_tenant: Any, kind: str) -> str:
    tenant_id = getattr(account_or_tenant, "tenant_id", None) or account_or_tenant.pk
    return f"tenant:{tenant_id}:google:{kind}"


def get_account(tenant: Tenant) -> IntegrationAccount | None:
    with tenant_context(tenant):
        return IntegrationAccount.objects.filter(provider=Provider.GOOGLE_DRIVE).first()


def connected_account(tenant: Tenant) -> IntegrationAccount | None:
    account = get_account(tenant)
    return account if account and account.status == IntegrationStatus.CONNECTED else None


# --- Connect ------------------------------------------------------------------------------


def start_connect(request: HttpRequest, tenant: Tenant) -> str:
    if not drive_enabled():
        raise OAuthError("google drive disabled")
    require_capability(request.user, tenant, Capability.INTEGRATION_MANAGE)
    verifier = secrets.token_urlsafe(64)
    state = secrets.token_urlsafe(32)
    request.session[SESSION_KEY] = {
        "state": state,
        "verifier": verifier,
        "tenant_id": str(tenant.pk),
        "user_id": str(request.user.pk),
        "created": time.time(),
    }
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=")
    audit.record(
        "integration.connect_started",
        tenant=tenant,
        actor=request.user,
        metadata={"provider": Provider.GOOGLE_DRIVE},
    )
    return google.GoogleClient().authorization_url(state=state, code_challenge=challenge.decode())


def complete_connect(
    request: HttpRequest,
    *,
    code: str,
    state: str,
    error: str = "",
    client: google.GoogleClient | None = None,
) -> Tenant:
    pending = request.session.pop(SESSION_KEY, None)  # single use, whatever happens next
    if not pending or not state or not hmac.compare_digest(str(pending["state"]), state):
        raise OAuthStateError("state mismatch")
    if time.time() - float(pending["created"]) > STATE_MAX_AGE_SECONDS:
        raise OAuthStateError("state expired")
    if str(request.user.pk) != pending["user_id"]:
        raise OAuthStateError("different user")
    tenant = Tenant.objects.get(pk=pending["tenant_id"])
    require_capability(request.user, tenant, Capability.INTEGRATION_MANAGE)
    if error:
        raise OAuthDenied(error[:64])
    if not code:
        raise OAuthStateError("missing code")

    client = client or google.GoogleClient()
    try:
        tokens = client.exchange_code(code, pending["verifier"])
    except google.GoogleError as exc:
        raise OAuthError(exc.code) from exc
    granted = set(str(tokens.get("scope", "")).split())
    refresh = tokens.get("refresh_token")
    if google.DRIVE_FILE_SCOPE not in granted or not refresh:
        client.revoke(str(refresh or tokens.get("access_token", "")))
        raise OAuthScopeError("drive.file not granted" if refresh else "no refresh token")

    with tenant_context(tenant):
        account, _ = IntegrationAccount.objects.get_or_create(provider=Provider.GOOGLE_DRIVE)
        account.status = IntegrationStatus.CONNECTED
        account.account_email = google.email_from_id_token(tokens.get("id_token"))
        account.scopes = sorted(granted)
        account.refresh_token_enc = encrypt(str(refresh), context=_context(tenant, "refresh"))
        account.access_token_enc = encrypt(
            str(tokens["access_token"]), context=_context(tenant, "access")
        )
        account.access_token_expires_at = timezone.now() + timedelta(
            seconds=int(tokens.get("expires_in", 3600))
        )
        account.root_folder_id, account.folder_ids = "", {}
        account.connected_by = request.user  # type: ignore[assignment]
        account.connected_at = timezone.now()
        account.last_error = ""
        account.save()
        audit.record(
            "integration.connected",
            obj=account,
            actor=request.user,
            metadata={
                "provider": Provider.GOOGLE_DRIVE,
                "account_domain": account.account_email.rpartition("@")[2],
            },
        )
        from apps.documents.services import drive_backend

        drive_backend(tenant, account, client).ensure_root()  # proves Drive works
        from apps.documents.models import StorageTarget
        from apps.documents.services import _set_target

        _set_target(tenant, StorageTarget.GOOGLE_DRIVE, request.user)
    return tenant


# --- Tokens -------------------------------------------------------------------------------


def access_token(
    account: IntegrationAccount, client: google.GoogleClient, *, force_refresh: bool = False
) -> str:
    if account.status != IntegrationStatus.CONNECTED or not account.refresh_token_enc:
        raise google.GoogleAuthRevoked("not_connected")
    fresh_until = timezone.now() + timedelta(seconds=60)
    if (
        not force_refresh
        and account.access_token_enc
        and account.access_token_expires_at
        and account.access_token_expires_at > fresh_until
    ):
        return decrypt(account.access_token_enc, context=_context(account, "access"))
    tokens = client.refresh(
        decrypt(account.refresh_token_enc, context=_context(account, "refresh"))
    )
    account.access_token_enc = encrypt(
        str(tokens["access_token"]), context=_context(account, "access")
    )
    account.access_token_expires_at = timezone.now() + timedelta(
        seconds=int(tokens.get("expires_in", 3600))
    )
    fields = ["access_token_enc", "access_token_expires_at", "updated_at"]
    if tokens.get("refresh_token"):  # Google may rotate it
        account.refresh_token_enc = encrypt(
            str(tokens["refresh_token"]), context=_context(account, "refresh")
        )
        fields.append("refresh_token_enc")
    account.save_in_own_tenant(fields)
    return str(tokens["access_token"])


def mark_revoked(account: IntegrationAccount, reason: str) -> None:
    """Access is gone: stop using it, drop the tokens, tell the owner on the dashboard."""
    if account.status == IntegrationStatus.REVOKED:
        return
    account.status = IntegrationStatus.REVOKED
    account.last_error = reason[:64]
    account.wipe_tokens()
    account.save_in_own_tenant()
    audit.record(
        "integration.access_lost",
        obj=account,
        tenant=account.tenant,
        metadata={"provider": account.provider, "reason": reason[:64]},
    )


# --- Disconnect / health ------------------------------------------------------------------


def disconnect(*, actor: Any, tenant: Tenant, client: google.GoogleClient | None = None) -> None:
    require_capability(actor, tenant, Capability.INTEGRATION_MANAGE)
    with tenant_context(tenant):
        account = (
            IntegrationAccount.objects.select_for_update()
            .filter(provider=Provider.GOOGLE_DRIVE)
            .first()
        )
        if account is None:
            return
        if account.refresh_token_enc:
            (client or google.GoogleClient()).revoke(
                decrypt(account.refresh_token_enc, context=_context(account, "refresh"))
            )
        account.wipe_tokens()
        account.status = IntegrationStatus.DISCONNECTED
        account.root_folder_id, account.folder_ids = "", {}
        account.save()
        audit.record(
            "integration.disconnected",
            obj=account,
            actor=actor,
            metadata={"provider": account.provider},
        )
        from apps.documents.models import StorageTarget
        from apps.documents.services import _set_target

        _set_target(tenant, StorageTarget.SERVER, actor)  # new files go to our server


def check_health(tenant: Tenant) -> Any:
    from apps.documents.services import drive_backend

    with tenant_context(tenant):
        account = IntegrationAccount.objects.filter(provider=Provider.GOOGLE_DRIVE).first()
        if account is None or account.status != IntegrationStatus.CONNECTED:
            return None
        status = drive_backend(tenant, account).health_check()
        account.refresh_from_db()
        account.last_checked_at = timezone.now()
        if account.status == IntegrationStatus.CONNECTED:
            account.last_error = "" if status.ok else status.detail[:64]
        account.save(update_fields=["last_checked_at", "last_error", "updated_at"])
        return status
