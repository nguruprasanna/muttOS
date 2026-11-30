from decimal import Decimal
from typing import Any

from django import forms
from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils.text import slugify
from django.utils.translation import gettext_lazy as _

from apps.identity.normalize import normalize_phone
from apps.tenants.models import Tenant, TenantSlugAlias
from apps.tenants.validators import validate_tenant_slug

from .models import DocumentKind, LegalEntityType

INDIAN_STATES = [
    "Andhra Pradesh",
    "Arunachal Pradesh",
    "Assam",
    "Bihar",
    "Chhattisgarh",
    "Goa",
    "Gujarat",
    "Haryana",
    "Himachal Pradesh",
    "Jharkhand",
    "Karnataka",
    "Kerala",
    "Madhya Pradesh",
    "Maharashtra",
    "Manipur",
    "Meghalaya",
    "Mizoram",
    "Nagaland",
    "Odisha",
    "Punjab",
    "Rajasthan",
    "Sikkim",
    "Tamil Nadu",
    "Telangana",
    "Tripura",
    "Uttar Pradesh",
    "Uttarakhand",
    "West Bengal",
    "Andaman and Nicobar Islands",
    "Chandigarh",
    "Dadra and Nagar Haveli and Daman and Diu",
    "Delhi",
    "Jammu and Kashmir",
    "Ladakh",
    "Lakshadweep",
    "Puducherry",
]


def _slug_taken(slug: str) -> bool:
    return (
        Tenant.objects.filter(primary_slug=slug).exists()
        or TenantSlugAlias.objects.filter(slug=slug).exists()
    )


class MuttRegistrationForm(forms.Form):
    name = forms.CharField(
        label=_("Name of the mutt"),
        max_length=200,
        help_text=_("e.g. Sri Raghavendra Swamy Mutt, Jayanagar"),
    )
    locality = forms.CharField(label=_("Area / town"), max_length=120)
    state = forms.ChoiceField(
        label=_("State"), choices=[(s, s) for s in INDIAN_STATES], initial="Karnataka"
    )
    slug = forms.CharField(
        label=_("Website address (optional)"),
        max_length=63,
        required=False,
        help_text=_("Leave empty and we will make one from the area name."),
    )
    default_language = forms.ChoiceField(
        label=_("Main language of the website"), choices=settings.LANGUAGES, initial="kn"
    )
    tradition = forms.CharField(
        label=_("Tradition / sampradaya (optional)"), max_length=100, required=False
    )
    representative_name = forms.CharField(label=_("Your name"), max_length=150)
    representative_role = forms.CharField(
        label=_("Your role at the mutt"),
        max_length=100,
        required=False,
        help_text=_("e.g. Trustee, Archaka, Manager"),
    )
    contact_phone = forms.CharField(label=_("Mutt phone number"), max_length=20, required=False)
    contact_email = forms.EmailField(label=_("Mutt email (optional)"), required=False)

    def clean_contact_phone(self) -> str:
        value = self.cleaned_data.get("contact_phone", "").strip()
        return normalize_phone(value) if value else ""

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        slug = (cleaned.get("slug") or "").strip().lower()
        if not slug and cleaned.get("locality"):
            base = slugify(cleaned["locality"])[:55] or "mutt"
            slug, n = base, 2
            while _slug_taken(slug) or len(slug) < 3:
                slug, n = f"{base}-{n}", n + 1
        if slug:
            try:
                validate_tenant_slug(slug)
            except ValidationError as exc:
                self.add_error("slug", exc)
            else:
                if _slug_taken(slug):
                    self.add_error("slug", _("This website address is already taken."))
        cleaned["slug"] = slug
        return cleaned


class FieldRegistrationForm(MuttRegistrationForm):
    latitude = forms.DecimalField(
        label=_("Latitude"),
        required=False,
        max_digits=9,
        decimal_places=6,
        min_value=Decimal(-90),
        max_value=Decimal(90),
    )
    longitude = forms.DecimalField(
        label=_("Longitude"),
        required=False,
        max_digits=9,
        decimal_places=6,
        min_value=Decimal(-180),
        max_value=Decimal(180),
    )
    address = forms.CharField(
        label=_("Full address"), widget=forms.Textarea(attrs={"rows": 3}), required=False
    )
    opening_hours_note = forms.CharField(
        label=_("Opening hours"), required=False, widget=forms.Textarea(attrs={"rows": 2})
    )
    field_notes = forms.CharField(
        label=_("Notes from the visit"), required=False, widget=forms.Textarea(attrs={"rows": 3})
    )


class ProfileForm(forms.Form):
    representative_name = forms.CharField(label=_("Representative name"), max_length=150)
    representative_role = forms.CharField(
        label=_("Role at the mutt"), max_length=100, required=False
    )
    contact_phone = forms.CharField(label=_("Mutt phone number"), max_length=20, required=False)
    contact_email = forms.EmailField(label=_("Mutt email"), required=False)
    address = forms.CharField(
        label=_("Full address"), widget=forms.Textarea(attrs={"rows": 3}), required=False
    )
    parent_matha = forms.CharField(
        label=_("Affiliated to (parent matha)"), max_length=200, required=False
    )
    legal_entity_type = forms.ChoiceField(label=_("Legal status"), choices=LegalEntityType.choices)
    registration_number = forms.CharField(
        label=_("Registration number (if any)"), max_length=100, required=False
    )
    opening_hours_note = forms.CharField(
        label=_("Opening hours"), required=False, widget=forms.Textarea(attrs={"rows": 2})
    )
    latitude = forms.DecimalField(
        required=False,
        max_digits=9,
        decimal_places=6,
        min_value=Decimal(-90),
        max_value=Decimal(90),
    )
    longitude = forms.DecimalField(
        required=False,
        max_digits=9,
        decimal_places=6,
        min_value=Decimal(-180),
        max_value=Decimal(180),
    )

    def clean_contact_phone(self) -> str:
        value = self.cleaned_data.get("contact_phone", "").strip()
        return normalize_phone(value) if value else ""


class DocumentUploadForm(forms.Form):
    kind = forms.ChoiceField(label=_("What is this document?"), choices=DocumentKind.choices)
    file = forms.FileField(
        label=_("File (PDF, JPG or PNG, up to 10 MB)"),
        widget=forms.ClearableFileInput(
            attrs={"accept": ".pdf,.jpg,.jpeg,.png,image/*,application/pdf"}
        ),
    )
    note = forms.CharField(label=_("Note (optional)"), max_length=250, required=False)


class ReasonForm(forms.Form):
    reason = forms.CharField(
        label=_("Reason (shown to the mutt)"),
        max_length=500,
        widget=forms.Textarea(attrs={"rows": 3}),
    )


class AssignOwnerForm(forms.Form):
    email = forms.EmailField(label=_("Representative's email"))
    name = forms.CharField(label=_("Representative's name"), max_length=150, required=False)


class LanguageForm(forms.Form):
    language = forms.ChoiceField(label=_("Add a language"), choices=settings.LANGUAGES)
