"""One-time-password login.

Codes are 6 digits from ``secrets``; only HMAC-SHA256 digests are stored. Limits:
attempts per challenge, requests per destination per hour, resend cooldown and
requests per IP per hour.

Delivery is synchronous and happens *before* the challenge is committed: if the
provider fails, the challenge is rolled back and the user is told immediately, rather
than being left waiting for a code that never comes. Codes are never queued (they would
sit in plaintext in the broker).

Channels: EMAIL always; SMS only when OTP_SMS_ENABLED (needs DLT registration in India).
"""

import hashlib
import hmac
import logging
import secrets
import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Protocol

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.db import transaction
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.core import ratelimit

from .models import OTPChallenge
from .normalize import Identifier

logger = logging.getLogger("muttos.otp")


class OTPError(Exception):
    user_message = _("That code did not work. Please try again.")


class OTPRateLimited(OTPError):
    user_message = _("Too many requests. Please wait a few minutes and try again.")


class OTPInvalid(OTPError):
    pass


class OTPExpired(OTPError):
    user_message = _("This code has expired. Please request a new one.")


class OTPChannelDisabled(OTPError):
    user_message = _("Sign-in by mobile number is not available yet. Please use your email.")


class OTPDeliveryFailed(OTPError):
    user_message = _("We could not send the code just now. Please try again in a minute.")


class OTPProvider(Protocol):
    def send(self, identifier: Identifier, code: str, purpose: str) -> None: ...


class MockOTPProvider:
    """Development/test provider. Logs the code instead of sending it. Refused in prod."""

    outbox: list[tuple[Identifier, str, str]] = []

    def send(self, identifier: Identifier, code: str, purpose: str) -> None:
        MockOTPProvider.outbox.append((identifier, code, purpose))
        logger.warning(
            "MOCK OTP for %s login: %s", identifier.channel, code, extra={"event": "otp.mock_sent"}
        )


class EmailOTPProvider:
    """Sends the code through Django's email backend (any SMTP server, or an API
    backend such as django-anymail later). Never logs the code or the address."""

    def send(self, identifier: Identifier, code: str, purpose: str) -> None:
        if identifier.channel != "EMAIL":
            raise OTPChannelDisabled()
        context = {
            "code": code,
            "minutes": settings.OTP_CODE_TTL_SECONDS // 60,
            "platform_name": settings.PLATFORM_NAME,
        }
        subject = render_to_string("identity/email/otp_subject.txt", context).strip()
        message = EmailMultiAlternatives(
            subject=subject,
            body=render_to_string("identity/email/otp_body.txt", context),
            to=[identifier.value],
        )
        message.attach_alternative(
            render_to_string("identity/email/otp_body.html", context), "text/html"
        )
        try:
            message.send(fail_silently=False)
        except Exception as exc:  # SMTP/network errors of every flavour
            logger.error(
                "OTP email delivery failed: %s",
                type(exc).__name__,
                extra={"event": "otp.email_failed"},
            )
            raise OTPDeliveryFailed() from exc
        logger.info("OTP email sent", extra={"event": "otp.email_sent"})


def channel_enabled(channel: str) -> bool:
    return channel == "EMAIL" or (channel == "SMS" and settings.OTP_SMS_ENABLED)


def get_provider(channel: str) -> OTPProvider:
    if not channel_enabled(channel):
        raise OTPChannelDisabled()
    if settings.OTP_PROVIDER == "mock":
        return MockOTPProvider()
    if settings.OTP_PROVIDER == "email" and channel == "EMAIL":
        return EmailOTPProvider()
    raise RuntimeError(f"No OTP provider configured for {channel} ({settings.OTP_PROVIDER!r})")


def _digest(*parts: str) -> str:
    key = settings.SECRET_KEY.encode()
    return hmac.new(key, "|".join(parts).encode(), hashlib.sha256).hexdigest()


def destination_digest(identifier: Identifier) -> str:
    return _digest("dest", identifier.channel, identifier.value)


@dataclass(frozen=True)
class IssuedChallenge:
    challenge_id: uuid.UUID
    expires_at: object


def request_otp(identifier: Identifier, *, ip: str, purpose: str = "login") -> IssuedChallenge:
    provider = get_provider(identifier.channel)  # refuses disabled channels up front
    if not ratelimit.hit(
        "otp-ip", ip, limit=settings.OTP_MAX_REQUESTS_PER_IP_PER_HOUR, window_seconds=3600
    ):
        raise OTPRateLimited()

    now = timezone.now()
    dest = destination_digest(identifier)
    with transaction.atomic():
        recent = (
            OTPChallenge.objects.select_for_update()
            .filter(destination_digest=dest, created_at__gte=now - timedelta(hours=1))
            .order_by("-created_at")
        )
        recent_list = list(recent)
        if len(recent_list) >= settings.OTP_MAX_REQUESTS_PER_HOUR:
            raise OTPRateLimited()
        if recent_list and (now - recent_list[0].created_at).total_seconds() < (
            settings.OTP_RESEND_COOLDOWN_SECONDS
        ):
            raise OTPRateLimited()

        challenge_id = uuid.uuid4()
        code = f"{secrets.randbelow(1_000_000):06d}"
        challenge = OTPChallenge.objects.create(
            id=challenge_id,
            channel=identifier.channel,
            destination_digest=dest,
            code_digest=_digest("code", str(challenge_id), code),
            purpose=purpose,
            created_at=now,
            expires_at=now + timedelta(seconds=settings.OTP_CODE_TTL_SECONDS),
        )
        # Raises OTPDeliveryFailed -> the atomic block rolls the challenge back.
        provider.send(identifier, code, purpose)
    return IssuedChallenge(challenge.id, challenge.expires_at)


def verify_otp(challenge_id: uuid.UUID, identifier: Identifier, code: str) -> None:
    """Consume the challenge if ``code`` matches. Raises OTPError otherwise.

    Failed attempts are committed even though an exception is raised, so the
    attempt limit cannot be bypassed by a rolled-back transaction.
    """
    code = (code or "").strip()
    error: OTPError | None = None
    with transaction.atomic():
        challenge = OTPChallenge.objects.select_for_update().filter(pk=challenge_id).first()
        if (
            challenge is None
            or challenge.consumed_at is not None
            or not hmac.compare_digest(challenge.destination_digest, destination_digest(identifier))
        ):
            raise OTPInvalid()
        if challenge.expires_at <= timezone.now():
            raise OTPExpired()
        if challenge.attempts >= settings.OTP_MAX_ATTEMPTS:
            raise OTPRateLimited()

        expected = _digest("code", str(challenge.pk), code)
        if (
            code.isdigit()
            and len(code) == 6
            and hmac.compare_digest(expected, challenge.code_digest)
        ):
            challenge.consumed_at = timezone.now()
            challenge.save(update_fields=["consumed_at"])
            return
        challenge.attempts += 1
        challenge.save(update_fields=["attempts"])
        error = OTPInvalid()
    raise error
