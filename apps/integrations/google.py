"""Minimal Google OAuth 2.0 + Drive v3 client (httpx, no Google SDK).

* Authorization-code flow with PKCE (S256), offline access, `drive.file` scope.
* Every call goes through `request()`, which retries rate limits/5xx/network errors
  with bounded exponential backoff + jitter (Google's documented recommendation) and
  maps failures to typed errors. Tokens are never logged.
* In GOOGLE_DRIVE_MODE="fake" the same code talks to apps.integrations.fake_google
  through an httpx transport – nothing leaves the machine.
"""

from __future__ import annotations

import base64
import json
import logging
import random
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlencode

import httpx
from django.conf import settings

logger = logging.getLogger("muttos.google")

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
FAKE_AUTH_PATH = "/integrations/google/fake/authorize/"
TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105 - a URL, not a secret
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
DRIVE_URL = "https://www.googleapis.com/drive/v3"
UPLOAD_URL = "https://www.googleapis.com/upload/drive/v3"
DRIVE_FILE_SCOPE = "https://www.googleapis.com/auth/drive.file"
FOLDER_MIME = "application/vnd.google-apps.folder"

MAX_ATTEMPTS = 5
BACKOFF_BASE_SECONDS = 0.5
BACKOFF_MAX_SECONDS = 16.0
RATE_LIMIT_REASONS = {"rateLimitExceeded", "userRateLimitExceeded", "backendError"}

# Patched in tests so retries do not actually wait.
sleep: Callable[[float], None] = time.sleep


class GoogleError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class GoogleAuthRevoked(GoogleError):
    """The grant is gone (user revoked access, password change, token expired)."""


class GoogleUnauthorized(GoogleError):
    """Access token rejected; refreshing it may help."""


class GoogleQuotaExceeded(GoogleError):
    """The Google account's storage is full."""


class GoogleTemporaryError(GoogleError):
    """Rate limit / server error / network problem that outlived our retries."""


class GoogleNotFound(GoogleError):
    pass


def _http() -> httpx.Client:
    if settings.GOOGLE_DRIVE_MODE == "fake":
        from .fake_google import FakeGoogle

        return httpx.Client(transport=FakeGoogle.from_settings().transport(), timeout=30)
    return httpx.Client(timeout=httpx.Timeout(30, connect=10))


def _reason(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return ""
    error = body.get("error")
    if isinstance(error, dict):
        errors = error.get("errors") or [{}]
        return str(errors[0].get("reason") or error.get("status") or "")
    return str(error or "")


def backoff_delay(attempt: int) -> float:
    jitter = random.uniform(0, 0.5)  # noqa: S311 - jitter, not cryptography
    return float(min(BACKOFF_BASE_SECONDS * (2**attempt), BACKOFF_MAX_SECONDS) + jitter)


class GoogleClient:
    def __init__(self, http: httpx.Client | None = None) -> None:
        self.http = http or _http()

    # --- OAuth ------------------------------------------------------------------------

    def authorization_url(self, *, state: str, code_challenge: str) -> str:
        params = {
            "client_id": settings.GOOGLE_OAUTH_CLIENT_ID,
            "redirect_uri": settings.GOOGLE_OAUTH_REDIRECT_URI,
            "response_type": "code",
            "scope": " ".join(settings.GOOGLE_OAUTH_SCOPES),
            "access_type": "offline",
            "prompt": "consent",  # guarantees a refresh token
            "include_granted_scopes": "false",
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
        base = FAKE_AUTH_PATH if settings.GOOGLE_DRIVE_MODE == "fake" else AUTH_URL
        return f"{base}?{urlencode(params)}"

    def _token_call(self, data: dict[str, str]) -> dict[str, Any]:
        payload = {
            "client_id": settings.GOOGLE_OAUTH_CLIENT_ID,
            "client_secret": settings.GOOGLE_OAUTH_CLIENT_SECRET,
            **data,
        }
        for attempt in range(MAX_ATTEMPTS):
            try:
                response = self.http.post(TOKEN_URL, data=payload)
            except httpx.TransportError as exc:
                if attempt == MAX_ATTEMPTS - 1:
                    raise GoogleTemporaryError("network") from exc
                sleep(backoff_delay(attempt))
                continue
            if response.status_code < 400:
                return dict(response.json())
            reason = _reason(response)
            if reason == "invalid_grant":
                raise GoogleAuthRevoked("invalid_grant")
            if response.status_code >= 500 or response.status_code == 429:
                if attempt == MAX_ATTEMPTS - 1:
                    raise GoogleTemporaryError(f"token_http_{response.status_code}")
                sleep(backoff_delay(attempt))
                continue
            raise GoogleError(f"token_{reason or response.status_code}")
        raise GoogleTemporaryError("token_retries_exhausted")  # pragma: no cover

    def exchange_code(self, code: str, code_verifier: str) -> dict[str, Any]:
        return self._token_call(
            {
                "grant_type": "authorization_code",
                "code": code,
                "code_verifier": code_verifier,
                "redirect_uri": settings.GOOGLE_OAUTH_REDIRECT_URI,
            }
        )

    def refresh(self, refresh_token: str) -> dict[str, Any]:
        return self._token_call({"grant_type": "refresh_token", "refresh_token": refresh_token})

    def revoke(self, token: str) -> None:
        try:
            self.http.post(REVOKE_URL, data={"token": token})
        except httpx.HTTPError:
            logger.warning(
                "Google token revocation failed", extra={"event": "google.revoke_failed"}
            )

    # --- API calls ----------------------------------------------------------------------

    def request(self, method: str, url: str, *, access_token: str, **kwargs: Any) -> httpx.Response:
        headers = {**kwargs.pop("headers", {}), "Authorization": f"Bearer {access_token}"}
        for attempt in range(MAX_ATTEMPTS):
            try:
                response = self.http.request(method, url, headers=headers, **kwargs)
            except httpx.TransportError as exc:
                if attempt == MAX_ATTEMPTS - 1:
                    raise GoogleTemporaryError("network") from exc
                sleep(backoff_delay(attempt))
                continue
            status = response.status_code
            if status < 400:
                return response
            reason = _reason(response)
            if status == 401:
                raise GoogleUnauthorized("unauthorized")
            if status == 404:
                raise GoogleNotFound("not_found")
            if status == 403 and reason == "storageQuotaExceeded":
                raise GoogleQuotaExceeded("storage_quota_exceeded")
            if status == 429 or status >= 500 or reason in RATE_LIMIT_REASONS:
                if attempt == MAX_ATTEMPTS - 1:
                    raise GoogleTemporaryError(f"http_{status}_{reason or 'retry'}")
                sleep(backoff_delay(attempt))
                continue
            raise GoogleError(f"http_{status}_{reason or 'error'}")
        raise GoogleTemporaryError("retries_exhausted")  # pragma: no cover


def email_from_id_token(id_token: str | None) -> str:
    """The id_token comes straight from Google's token endpoint over TLS in exchange for
    our client secret, so its payload may be read without re-verifying the signature
    (Google's guidance for this server-side case). Used only for display."""
    if not id_token or id_token.count(".") != 2:
        return ""
    payload = id_token.split(".")[1]
    payload += "=" * (-len(payload) % 4)
    try:
        return str(json.loads(base64.urlsafe_b64decode(payload)).get("email", ""))
    except (ValueError, json.JSONDecodeError):
        return ""
