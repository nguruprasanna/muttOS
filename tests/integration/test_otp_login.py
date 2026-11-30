from datetime import timedelta

import pytest
from django.conf import settings
from django.utils import timezone

from apps.identity.models import OTPChallenge, User
from apps.identity.normalize import Identifier, normalize_phone
from apps.identity.otp import (
    MockOTPProvider,
    OTPChannelDisabled,
    OTPDeliveryFailed,
    OTPExpired,
    OTPInvalid,
    OTPRateLimited,
    request_otp,
    verify_otp,
)

EMAIL = Identifier("EMAIL", "devotee@example.test")
PHONE = Identifier("SMS", "+919845012345")


def issue(identifier=EMAIL, ip="10.0.0.1"):  # type: ignore[no-untyped-def]
    issued = request_otp(identifier, ip=ip)
    return issued, MockOTPProvider.outbox[-1][1]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("98450 12345", "+919845012345"),
        ("098450-12345", "+919845012345"),
        ("+91 98450 12345", "+919845012345"),
        ("919845012345", "+919845012345"),
        ("+1 415 555 0100", "+14155550100"),
    ],
)
def test_phone_normalisation(raw, expected) -> None:  # type: ignore[no-untyped-def]
    assert normalize_phone(raw) == expected


def test_correct_code_verifies_once(db) -> None:  # type: ignore[no-untyped-def]
    issued, code = issue()
    verify_otp(issued.challenge_id, EMAIL, code)
    with pytest.raises(OTPInvalid):
        verify_otp(issued.challenge_id, EMAIL, code)


def test_code_is_not_stored_in_clear(db) -> None:  # type: ignore[no-untyped-def]
    issued, code = issue()
    challenge = OTPChallenge.objects.get(pk=issued.challenge_id)
    assert code not in challenge.code_digest
    assert EMAIL.value not in challenge.destination_digest


def test_code_bound_to_destination(db) -> None:  # type: ignore[no-untyped-def]
    issued, code = issue()
    with pytest.raises(OTPInvalid):
        verify_otp(issued.challenge_id, Identifier("EMAIL", "other@example.test"), code)


def test_attempts_are_limited_and_persist(db) -> None:  # type: ignore[no-untyped-def]
    issued, code = issue()
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(settings.OTP_MAX_ATTEMPTS):
        with pytest.raises(OTPInvalid):
            verify_otp(issued.challenge_id, EMAIL, wrong)
    with pytest.raises(OTPRateLimited):
        verify_otp(issued.challenge_id, EMAIL, code)  # even the right code is now refused


def test_expired_code_refused(db) -> None:  # type: ignore[no-untyped-def]
    issued, code = issue()
    OTPChallenge.objects.filter(pk=issued.challenge_id).update(
        expires_at=timezone.now() - timedelta(seconds=1)
    )
    with pytest.raises(OTPExpired):
        verify_otp(issued.challenge_id, EMAIL, code)


def test_resend_cooldown_and_hourly_limit(db) -> None:  # type: ignore[no-untyped-def]
    issue()
    with pytest.raises(OTPRateLimited):
        issue()  # within cooldown
    OTPChallenge.objects.update(created_at=timezone.now() - timedelta(minutes=5))
    for _ in range(settings.OTP_MAX_REQUESTS_PER_HOUR - 1):
        issue()
        OTPChallenge.objects.update(created_at=timezone.now() - timedelta(minutes=5))
    with pytest.raises(OTPRateLimited):
        issue()


def test_per_ip_limit(db, settings) -> None:  # type: ignore[no-untyped-def]
    settings.OTP_MAX_REQUESTS_PER_IP_PER_HOUR = 2
    issue(Identifier("EMAIL", "d1@example.test"))
    issue(Identifier("EMAIL", "d2@example.test"))
    with pytest.raises(OTPRateLimited):
        issue(Identifier("EMAIL", "d3@example.test"))


def test_login_flow_creates_user_and_rotates_session(
    client, db, django_capture_on_commit_callbacks
) -> None:  # type: ignore[no-untyped-def]
    client.get("/accounts/login/")
    with django_capture_on_commit_callbacks(execute=True):
        response = client.post(
            "/accounts/login/?next=/somewhere/", {"identifier": "Devotee@Example.test"}
        )
    assert response.status_code == 302 and response.url == "/accounts/login/verify/"
    session_before = client.session.session_key
    code = MockOTPProvider.outbox[-1][1]

    response = client.post("/accounts/login/verify/", {"code": code})
    assert response.status_code == 302 and response.url == "/somewhere/"
    assert client.session.session_key != session_before
    user = User.objects.get(email="devotee@example.test")
    assert str(client.session["_auth_user_id"]) == str(user.pk)


def test_login_refuses_offsite_next(client, db, django_capture_on_commit_callbacks) -> None:  # type: ignore[no-untyped-def]
    with django_capture_on_commit_callbacks(execute=True):
        client.post(
            "/accounts/login/?next=https://evil.example/", {"identifier": "a@b.example.test"}
        )
    code = MockOTPProvider.outbox[-1][1]
    response = client.post("/accounts/login/verify/", {"code": code})
    assert response.url == "/"


def test_wrong_code_shows_error_and_does_not_log_in(
    client, db, django_capture_on_commit_callbacks
) -> None:  # type: ignore[no-untyped-def]
    with django_capture_on_commit_callbacks(execute=True):
        client.post("/accounts/login/", {"identifier": "a@b.example.test"})
    code = MockOTPProvider.outbox[-1][1]
    wrong = "000000" if code != "000000" else "111111"
    response = client.post("/accounts/login/verify/", {"code": wrong})
    assert response.status_code == 200
    assert "_auth_user_id" not in client.session
    assert OTPChallenge.objects.get().attempts == 1


def test_inactive_user_cannot_log_in(client, db, django_capture_on_commit_callbacks) -> None:  # type: ignore[no-untyped-def]
    User.objects.create_user(email="gone@b.example.test", is_active=False)
    with django_capture_on_commit_callbacks(execute=True):
        client.post("/accounts/login/", {"identifier": "gone@b.example.test"})
    response = client.post("/accounts/login/verify/", {"code": MockOTPProvider.outbox[-1][1]})
    assert response.status_code == 200
    assert "_auth_user_id" not in client.session


def test_logout_requires_post(client, tenant_a, owner_a) -> None:  # type: ignore[no-untyped-def]
    from tests.factories import login

    login(client, owner_a)
    assert client.get("/accounts/logout/").status_code == 405
    assert client.post("/accounts/logout/").status_code == 302
    assert "_auth_user_id" not in client.session


# --- SMS disabled, email delivery -----------------------------------------------------


def test_sms_login_refused_while_disabled(client, db) -> None:  # type: ignore[no-untyped-def]
    response = client.post("/accounts/login/", {"identifier": "98450 12345"})
    assert response.status_code == 200
    assert "not available yet" in response.content.decode()
    assert OTPChallenge.objects.count() == 0 and not MockOTPProvider.outbox


def test_sms_refused_at_service_layer_too(db) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(OTPChannelDisabled):
        request_otp(PHONE, ip="10.0.0.1")
    assert OTPChallenge.objects.count() == 0


def test_sms_works_when_explicitly_enabled(db, settings) -> None:  # type: ignore[no-untyped-def]
    settings.OTP_SMS_ENABLED = True
    issued, code = issue(PHONE)
    verify_otp(issued.challenge_id, PHONE, code)


def test_login_form_asks_for_email_only(client, db) -> None:  # type: ignore[no-untyped-def]
    content = client.get("/accounts/login/").content.decode()
    assert "Email address" in content and 'type="email"' in content


def test_email_provider_sends_code(db, settings, mailoutbox) -> None:  # type: ignore[no-untyped-def]
    settings.OTP_PROVIDER = "email"
    issued = request_otp(EMAIL, ip="10.0.0.1")
    assert len(mailoutbox) == 1
    message = mailoutbox[0]
    assert message.to == ["devotee@example.test"]
    assert message.from_email == settings.DEFAULT_FROM_EMAIL
    code = message.subject.split()[0]
    assert code.isdigit() and len(code) == 6
    assert code in message.body and code in message.alternatives[0][0]
    verify_otp(issued.challenge_id, EMAIL, code)


def test_email_failure_rolls_back_challenge_and_tells_user(
    client, db, settings, monkeypatch
) -> None:  # type: ignore[no-untyped-def]
    import smtplib

    settings.OTP_PROVIDER = "email"

    def broken_send(self, fail_silently=False):  # type: ignore[no-untyped-def]
        raise smtplib.SMTPServerDisconnected("down")

    monkeypatch.setattr("django.core.mail.EmailMultiAlternatives.send", broken_send)
    with pytest.raises(OTPDeliveryFailed):
        request_otp(EMAIL, ip="10.0.0.1")
    assert OTPChallenge.objects.count() == 0

    response = client.post("/accounts/login/", {"identifier": "devotee@example.test"})
    assert response.status_code == 200
    assert "could not send the code" in response.content.decode()
    assert "muttos_otp_challenge" not in client.session
