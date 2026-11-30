"""Sign in with Google / Microsoft (OpenID Connect, authorization code + PKCE).

Security:
  * state (single use, 10 min, bound to this browser session) + nonce + PKCE S256;
  * the ID token comes straight from the provider's token endpoint over TLS in exchange
    for our client secret (OIDC Core 3.1.3.7 allows skipping signature verification in
    this case); we still validate iss, aud, exp and nonce;
  * accounts are keyed by (provider, subject). An existing account is linked by email
    ONLY when the provider vouches the email is verified – Google `email_verified`;
    Microsoft personal accounts, or the `xms_edov` claim for work accounts (avoids the
    "nOAuth" account-takeover pattern with unverified Entra ID emails).

SOCIAL_LOGIN_MODE: "fake" (local simulated provider), "live" or "disabled".
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import httpx
from django.conf import settings
from django.core.cache import cache

SESSION_KEY = "muttos_oidc"
STATE_MAX_AGE = 600
MICROSOFT_CONSUMER_TENANT = "9188040d-6c67-4c5b-b112-36a304b66dad"


@dataclass(frozen=True)
class Provider:
    key: str
    label: str
    authorize_url: str
    token_url: str
    issuer: re.Pattern[str]

    @property
    def client_id(self) -> str:
        return str(getattr(settings, f"{self.key.upper()}_LOGIN_CLIENT_ID", ""))

    @property
    def client_secret(self) -> str:
        return str(getattr(settings, f"{self.key.upper()}_LOGIN_CLIENT_SECRET", ""))

    @property
    def redirect_uri(self) -> str:
        return f"{settings.PLATFORM_PUBLIC_URL}/accounts/oidc/{self.key}/callback/"


PROVIDERS = {
    "google": Provider(
        "google",
        "Google",
        "https://accounts.google.com/o/oauth2/v2/auth",
        "https://oauth2.googleapis.com/token",
        re.compile(r"^(https://)?accounts\.google\.com$"),
    ),
    "microsoft": Provider(
        "microsoft",
        "Microsoft",
        "https://login.microsoftonline.com/common/oauth2/v2.0/authorize",
        "https://login.microsoftonline.com/common/oauth2/v2.0/token",
        re.compile(r"^https://login\.microsoftonline\.com/[0-9a-f-]{36}/v2\.0$"),
    ),
}


class SocialLoginError(Exception):
    user_message = "Sign-in did not complete. Please try again."


class StateError(SocialLoginError):
    user_message = "This sign-in link has expired. Please try again."


class UnverifiedEmail(SocialLoginError):
    user_message = (
        "Your account did not share a verified email address. "
        "Please sign in with an email code instead."
    )


def enabled() -> bool:
    return settings.SOCIAL_LOGIN_MODE in ("fake", "live")


def get_provider(key: str) -> Provider:
    if key not in PROVIDERS or not enabled():
        raise SocialLoginError("unknown provider")
    return PROVIDERS[key]


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def start(session: Any, provider: Provider, next_url: str) -> str:
    verifier, state, nonce = (
        secrets.token_urlsafe(64),
        secrets.token_urlsafe(32),
        secrets.token_urlsafe(24),
    )
    session[SESSION_KEY] = {
        "provider": provider.key,
        "state": state,
        "nonce": nonce,
        "verifier": verifier,
        "created": time.time(),
        "next": next_url,
    }
    params = {
        "client_id": provider.client_id,
        "redirect_uri": provider.redirect_uri,
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "nonce": nonce,
        "code_challenge": _b64(hashlib.sha256(verifier.encode()).digest()),
        "code_challenge_method": "S256",
        "prompt": "select_account",
    }
    base = (
        f"/accounts/oidc/fake/{provider.key}/authorize/"
        if settings.SOCIAL_LOGIN_MODE == "fake"
        else provider.authorize_url
    )
    return f"{base}?{urlencode(params)}"


@dataclass(frozen=True)
class Identity:
    provider: str
    subject: str
    email: str
    email_verified: bool
    name: str


def _http() -> httpx.Client:
    if settings.SOCIAL_LOGIN_MODE == "fake":
        return httpx.Client(transport=httpx.MockTransport(_fake_token_endpoint), timeout=10)
    return httpx.Client(timeout=httpx.Timeout(15, connect=5))


def _claims(id_token: str) -> dict[str, Any]:
    try:
        payload = id_token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        return dict(json.loads(base64.urlsafe_b64decode(payload)))
    except (IndexError, ValueError) as exc:
        raise SocialLoginError("bad id_token") from exc


def complete(
    session: Any, provider: Provider, *, code: str, state: str, error: str
) -> tuple[Identity, str]:
    pending = session.pop(SESSION_KEY, None)  # single use
    if (
        not pending
        or pending.get("provider") != provider.key
        or not state
        or not hmac.compare_digest(str(pending["state"]), state)
    ):
        raise StateError("state")
    if time.time() - float(pending["created"]) > STATE_MAX_AGE:
        raise StateError("expired")
    if error or not code:
        raise SocialLoginError(error or "no code")
    with _http() as client:
        response = client.post(
            provider.token_url,
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": provider.redirect_uri,
                "client_id": provider.client_id,
                "client_secret": provider.client_secret,
                "code_verifier": pending["verifier"],
            },
        )
    if response.status_code != 200 or "id_token" not in response.json():
        raise SocialLoginError("token exchange failed")
    claims = _claims(response.json()["id_token"])
    if not provider.issuer.match(str(claims.get("iss", ""))):
        raise SocialLoginError("issuer")
    if claims.get("aud") != provider.client_id:
        raise SocialLoginError("audience")
    if float(claims.get("exp", 0)) < time.time():
        raise SocialLoginError("expired token")
    if not hmac.compare_digest(str(claims.get("nonce", "")), str(pending["nonce"])):
        raise SocialLoginError("nonce")
    email = str(claims.get("email") or "").strip().lower()
    if provider.key == "google":
        verified = claims.get("email_verified") is True
        subject = str(claims["sub"])
    else:
        verified = bool(email) and (
            claims.get("tid") == MICROSOFT_CONSUMER_TENANT or claims.get("xms_edov") is True
        )
        subject = f"{claims.get('tid')}:{claims.get('oid') or claims['sub']}"
    return (
        Identity(provider.key, subject, email, verified, str(claims.get("name", ""))),
        str(pending.get("next") or ""),
    )


# --- Fake identity provider (development & tests) ----------------------------------------


def fake_issue_code(
    *, provider: Provider, params: dict[str, str], email: str, name: str, verified: bool = True
) -> str:
    if settings.SOCIAL_LOGIN_MODE != "fake":
        raise SocialLoginError("fake provider disabled")
    code = "fake-oidc-" + secrets.token_urlsafe(16)
    cache.set(
        f"fake-oidc:{code}",
        {
            "provider": provider.key,
            "challenge": params.get("code_challenge", ""),
            "nonce": params.get("nonce", ""),
            "client_id": params.get("client_id", ""),
            "redirect_uri": params.get("redirect_uri", ""),
            "email": email,
            "name": name,
            "verified": verified,
        },
        timeout=300,
    )
    return code


def _fake_token_endpoint(request: httpx.Request) -> httpx.Response:
    from urllib.parse import parse_qs

    form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
    record = cache.get(f"fake-oidc:{form.get('code', '')}")
    cache.delete(f"fake-oidc:{form.get('code', '')}")
    if record is None:
        return httpx.Response(400, json={"error": "invalid_grant"})
    challenge = _b64(hashlib.sha256(form.get("code_verifier", "").encode()).digest())
    if challenge != record["challenge"] or form.get("redirect_uri") != record["redirect_uri"]:
        return httpx.Response(400, json={"error": "invalid_grant"})
    sub = hashlib.sha256(record["email"].encode()).hexdigest()[:24]
    if record["provider"] == "google":
        claims = {
            "iss": "https://accounts.google.com",
            "sub": sub,
            "email_verified": record["verified"],
        }
    else:
        claims = {
            "iss": f"https://login.microsoftonline.com/{MICROSOFT_CONSUMER_TENANT}/v2.0",
            "tid": MICROSOFT_CONSUMER_TENANT
            if record["verified"]
            else "00000000-1111-2222-3333-444444444444",
            "oid": sub,
            "sub": sub,
        }
    claims.update(
        {
            "aud": record["client_id"],
            "exp": time.time() + 600,
            "nonce": record["nonce"],
            "email": record["email"],
            "name": record["name"],
        }
    )
    token = ".".join([_b64(b'{"alg":"none"}'), _b64(json.dumps(claims).encode()), "fake"])
    return httpx.Response(
        200, json={"id_token": token, "access_token": "fake", "token_type": "Bearer"}
    )
