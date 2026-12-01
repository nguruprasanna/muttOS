from typing import Any

from django import forms
from django.utils.translation import gettext_lazy as _

from .models import GB, MB, StoragePlan


class PlanForm(forms.ModelForm):
    """Edits a plan in friendly units (₹, GB, MB) instead of paise and bytes."""

    price_rupees = forms.IntegerField(label=_("Price per month (₹)"), min_value=0)
    storage_gb = forms.IntegerField(label=_("Server storage (GB)"), min_value=1, max_value=10_000)
    max_upload_mb = forms.IntegerField(
        label=_("Largest single file (MB)"),
        min_value=1,
        max_value=250,
        help_text=_("Up to 250 MB (platform limit)."),
    )

    class Meta:
        model = StoragePlan
        fields = [
            "name",
            "allow_video",
            "allow_gateways",
            "max_resources",
            "is_active",
            "is_default",
        ]

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.fields["price_rupees"].initial = self.instance.monthly_price_paise // 100
            self.fields["storage_gb"].initial = self.instance.storage_quota_bytes // GB
            self.fields["max_upload_mb"].initial = self.instance.max_upload_bytes // MB

    def save(self, commit: bool = True) -> StoragePlan:
        plan: StoragePlan = super().save(commit=False)
        plan.monthly_price_paise = self.cleaned_data["price_rupees"] * 100
        plan.storage_quota_bytes = self.cleaned_data["storage_gb"] * GB
        plan.max_upload_bytes = self.cleaned_data["max_upload_mb"] * MB
        if plan.is_default:
            StoragePlan.objects.exclude(pk=plan.pk).update(is_default=False)
        if commit:
            plan.save()
        return plan


class AssignPlanForm(forms.Form):
    plan = forms.ModelChoiceField(
        label=_("Plan"), queryset=StoragePlan.objects.filter(is_active=True)
    )
    valid_until = forms.DateField(
        label=_("Paid until (optional)"),
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    note = forms.CharField(label=_("Note (e.g. payment reference)"), max_length=200, required=False)
