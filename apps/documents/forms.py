from django import forms
from django.utils.translation import gettext_lazy as _

from .folders import staff_choices


class UploadForm(forms.Form):
    folder = forms.ChoiceField(label=_("Folder"), choices=staff_choices)
    file = forms.FileField(
        label=_("File (PDF, JPG or PNG, up to 10 MB)"),
        widget=forms.ClearableFileInput(
            attrs={"accept": ".pdf,.jpg,.jpeg,.png,image/*,application/pdf"}
        ),
    )


class MoveForm(forms.Form):
    folder = forms.ChoiceField(label=_("Move to"), choices=staff_choices)
