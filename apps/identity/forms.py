from typing import Any

from django import forms
from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

from .normalize import Identifier, parse_identifier


class LoginStartForm(forms.Form):
    identifier = forms.CharField(
        label=_("Mobile number or email"),
        max_length=254,
        widget=forms.TextInput(
            attrs={"autocomplete": "username", "inputmode": "email", "autofocus": True}
        ),
    )

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.sms_enabled = settings.OTP_SMS_ENABLED
        if not self.sms_enabled:
            self.fields["identifier"].label = _("Email address")
            self.fields["identifier"].widget.attrs.update(
                {"autocomplete": "email", "type": "email", "placeholder": "name@example.com"}
            )

    def clean_identifier(self) -> Identifier:
        raw = self.cleaned_data["identifier"]
        if not self.sms_enabled and "@" not in raw:
            raise ValidationError(
                _("Sign-in by mobile number is not available yet. Please enter your email."),
                code="sms_disabled",
            )
        try:
            return parse_identifier(raw)
        except ValidationError:
            raise
        except Exception as exc:  # pragma: no cover - defensive
            raise ValidationError(_("Enter a valid mobile number or email.")) from exc


class LoginVerifyForm(forms.Form):
    code = forms.CharField(
        label=_("6-digit code"),
        min_length=6,
        max_length=6,
        widget=forms.TextInput(
            attrs={
                "autocomplete": "one-time-code",
                "inputmode": "numeric",
                "pattern": "[0-9]*",
                "autofocus": True,
            }
        ),
    )
