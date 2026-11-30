"""Normalisation of login identifiers (email / mobile number)."""

import re
from dataclasses import dataclass
from typing import Literal

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.utils.translation import gettext_lazy as _

E164_RE = re.compile(r"^\+[1-9]\d{7,14}$")


def normalize_email(value: str) -> str:
    value = value.strip().lower()
    validate_email(value)
    return value


def normalize_phone(value: str, default_country_code: str = "91") -> str:
    """Return an E.164 number. Bare 10-digit Indian mobile numbers get +91."""
    digits = re.sub(r"[\s().-]", "", value.strip())
    if digits.startswith("00"):
        digits = "+" + digits[2:]
    if not digits.startswith("+"):
        if re.fullmatch(r"0?[6-9]\d{9}", digits):
            digits = f"+{default_country_code}{digits[-10:]}"
        elif re.fullmatch(r"91[6-9]\d{9}", digits):
            digits = "+" + digits
        else:
            raise ValidationError(_("Enter a valid mobile number."), code="invalid_phone")
    if not E164_RE.match(digits):
        raise ValidationError(_("Enter a valid mobile number."), code="invalid_phone")
    return digits


def validate_e164(value: str) -> None:
    if not E164_RE.match(value):
        raise ValidationError(_("Phone numbers must be stored in E.164 format."))


@dataclass(frozen=True)
class Identifier:
    channel: Literal["EMAIL", "SMS"]
    value: str


def parse_identifier(raw: str) -> Identifier:
    raw = raw.strip()
    if "@" in raw:
        try:
            return Identifier("EMAIL", normalize_email(raw))
        except ValidationError as exc:
            raise ValidationError(_("Enter a valid email address."), code="invalid_email") from exc
    return Identifier("SMS", normalize_phone(raw))
