"""Devotees (also the donors): the people a mutt issues receipts to.

Classified MEDIUM (docs/security.md): never put names, phone numbers or addresses in
logs or audit metadata. Looked up at the counter by exact mobile number.
"""

import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from apps.tenants.models import TenantOwnedModel


class Devotee(TenantOwnedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(_("name"), max_length=150)
    phone = models.CharField(_("mobile"), max_length=20, blank=True)  # E.164
    email = models.EmailField(_("email"), blank=True)
    address = models.TextField(_("address"), blank=True)
    gotra = models.CharField(_("gotra"), max_length=80, blank=True)
    nakshatra = models.CharField(_("nakshatra"), max_length=80, blank=True)
    # Messages beyond receipts (festival reminders etc.) only with consent.
    accepts_messages = models.BooleanField(_("may receive mutt news"), default=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "phone"], condition=~Q(phone=""), name="one_devotee_per_mobile"
            ),
        ]
        indexes = [models.Index(fields=["tenant", "name"])]

    def __str__(self) -> str:
        return self.name
