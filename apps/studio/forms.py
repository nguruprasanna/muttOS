from typing import Any

from django import forms
from django.conf import settings
from django.utils.translation import gettext_lazy as _

from apps.identity.roles import PlatformRole
from apps.onboarding.forms import INDIAN_STATES, MuttRegistrationForm


class AddMuttForm(MuttRegistrationForm):
    """What the team knows when adding a mutt. Contact person/legal data come later."""

    brief = forms.CharField(
        label=_("Tell the AI about this mutt"),
        required=False,
        widget=forms.Textarea(
            attrs={
                "rows": 6,
                "placeholder": _(
                    "e.g. Sri Raghavendra Swamy mutt in Jayanagar, run by a family trust "
                    "since 1960. Daily pooja 6:30–12:30 and 5:30–8:30. Annadana every "
                    "Thursday. Aradhana in August. Warm, devotional; mostly older devotees."
                ),
            }
        ),
        help_text=_("Facts only – the AI will not invent dates, timings or history."),
    )
    address = forms.CharField(
        label=_("Public address"), required=False, widget=forms.Textarea(attrs={"rows": 2})
    )
    phone = forms.CharField(label=_("Public phone"), max_length=20, required=False)

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        for name in (
            "representative_name",
            "representative_role",
            "contact_phone",
            "contact_email",
        ):
            self.fields.pop(name, None)
        self.fields["state"].choices = [(s, s) for s in INDIAN_STATES]  # type: ignore[attr-defined]


class AskForm(forms.Form):
    instruction = forms.CharField(
        max_length=4000,
        widget=forms.Textarea(
            attrs={
                "rows": 3,
                "placeholder": _(
                    "Describe what you want – e.g. “Make it more festive, "
                    "and put the Aradhana first.”"
                ),
            }
        ),
    )


class TeamInviteForm(forms.Form):
    email = forms.EmailField(label=_("Email"))
    name = forms.CharField(label=_("Name"), max_length=150, required=False)
    role = forms.ChoiceField(
        label=_("Role"), choices=PlatformRole.choices, initial=PlatformRole.PLATFORM_TEAM
    )


LANGUAGE_CHOICES = settings.LANGUAGES
