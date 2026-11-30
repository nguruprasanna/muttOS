"""Sign in with Google / Microsoft (simulated identity provider)."""

from urllib.parse import parse_qs, urlsplit

import pytest

from apps.identity import social
from apps.identity.models import SocialIdentity, User
from apps.identity.roles import PlatformRole


def sign_in(client, provider: str, email: str, *, verified: bool = True, tamper=None):  # type: ignore[no-untyped-def]
    start = client.get(f"/accounts/oidc/{provider}/start/")
    params = {k: v[0] for k, v in parse_qs(urlsplit(start.url).query).items()}
    assert params["code_challenge_method"] == "S256" and params["nonce"]
    code = social.fake_issue_code(
        provider=social.PROVIDERS[provider],
        params=params,
        email=email,
        name="Test Person",
        verified=verified,
    )
    state = params["state"]
    if tamper:
        state = tamper(client, state)
    return client.get(f"/accounts/oidc/{provider}/callback/", {"code": code, "state": state})


@pytest.mark.parametrize("provider", ["google", "microsoft"])
def test_new_user_signs_in_and_is_remembered(client, db, provider) -> None:  # type: ignore[no-untyped-def]
    response = sign_in(client, provider, "devotee@example.test")
    assert response.status_code == 302 and "_auth_user_id" in client.session
    user = User.objects.get(email="devotee@example.test")
    assert SocialIdentity.objects.get(user=user).provider == provider
    client.logout()
    sign_in(client, provider, "devotee@example.test")
    assert User.objects.filter(email="devotee@example.test").count() == 1


def test_platform_staff_land_in_the_studio(client, db) -> None:  # type: ignore[no-untyped-def]
    User.objects.create_user(
        email="lead@team.example.test", platform_role=PlatformRole.PLATFORM_ADMIN
    )
    response = sign_in(client, "google", "lead@team.example.test")
    assert response.url == "/studio/"


def test_existing_account_linked_only_with_verified_email(client, db) -> None:  # type: ignore[no-untyped-def]
    existing = User.objects.create_user(email="owner@mutt.example.test")
    # Unverified Microsoft work-account email must NOT take over the existing account (nOAuth).
    response = sign_in(client, "microsoft", "owner@mutt.example.test", verified=False)
    assert "_auth_user_id" not in client.session
    assert not SocialIdentity.objects.exists()
    page = client.get(response.url).content.decode()
    assert "verified email" in page
    sign_in(client, "google", "owner@mutt.example.test", verified=True)
    assert str(client.session["_auth_user_id"]) == str(existing.pk)


def _wrong_state(client, state):  # type: ignore[no-untyped-def]
    return "attacker-state"


def _wrong_nonce(client, state):  # type: ignore[no-untyped-def]
    session = client.session
    session[social.SESSION_KEY]["nonce"] = "different"
    session.save()
    return state


@pytest.mark.parametrize("tamper", [_wrong_state, _wrong_nonce])
def test_state_and_nonce_attacks_rejected(client, db, tamper) -> None:  # type: ignore[no-untyped-def]
    sign_in(client, "google", "x@example.test", tamper=tamper)
    assert "_auth_user_id" not in client.session
    assert not User.objects.filter(email="x@example.test").exists()


def test_replayed_callback_rejected(client, db) -> None:  # type: ignore[no-untyped-def]
    start = client.get("/accounts/oidc/google/start/")
    params = {k: v[0] for k, v in parse_qs(urlsplit(start.url).query).items()}
    code = social.fake_issue_code(
        provider=social.PROVIDERS["google"], params=params, email="r@example.test", name="R"
    )
    client.get("/accounts/oidc/google/callback/", {"code": code, "state": params["state"]})
    client.logout()
    client.get("/accounts/oidc/google/callback/", {"code": code, "state": params["state"]})
    assert "_auth_user_id" not in client.session


def test_disabled_mode_hides_social_login(client, db, settings) -> None:  # type: ignore[no-untyped-def]
    settings.SOCIAL_LOGIN_MODE = "disabled"
    assert client.get("/accounts/oidc/google/start/").status_code == 404
    assert "Continue with Google" not in client.get("/accounts/login/").content.decode()


def test_login_page_offers_google_and_microsoft(client, db) -> None:  # type: ignore[no-untyped-def]
    html = client.get("/accounts/login/").content.decode()
    assert "Continue with Google" in html and "Continue with Microsoft" in html


def test_self_registration_is_off_until_rolled_out(client, db, settings) -> None:  # type: ignore[no-untyped-def]
    from tests.factories import login, make_user

    settings.SELF_REGISTRATION_ENABLED = False
    login(client, make_user("someone@example.test"))
    html = client.get("/register/").content.decode()
    assert "Coming soon" in html and "<form" not in html.split("Coming soon")[1]
