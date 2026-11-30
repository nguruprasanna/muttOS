from django import forms
from django.utils.translation import gettext_lazy as _

from .folders import staff_choices
from .models import StorageTarget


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


class StorageTargetForm(forms.Form):
    target = forms.ChoiceField(
        label=_("Save new files to"), widget=forms.RadioSelect, choices=StorageTarget.choices
    )
