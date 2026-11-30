import uuid
from typing import Any

from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from .context import CrossTenantWriteError, TenantContextMissing, get_current_tenant
from .validators import validate_language, validate_tenant_slug


class TenantStatus(models.TextChoices):
    DRAFT = "DRAFT", _("Draft")
    SUBMITTED = "SUBMITTED", _("Submitted for verification")
    UNDER_REVIEW = "UNDER_REVIEW", _("Under review")
    VERIFIED = "VERIFIED", _("Verified")
    SUSPENDED = "SUSPENDED", _("Suspended")


class PublicationStatus(models.TextChoices):
    UNPUBLISHED = "UNPUBLISHED", _("Not published")
    PUBLISHED = "PUBLISHED", _("Published")


class Tenant(models.Model):
    """A mutt / religious institution. The UUID is the permanent identity; the slug is
    only the current public address (old slugs live on as TenantSlugAlias redirects).

    This registry table is intentionally NOT under RLS: it holds only public-facing
    identity needed for routing. Private institution data belongs in tenant-owned models.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=200)
    primary_slug = models.CharField(max_length=63, unique=True, validators=[validate_tenant_slug])
    status = models.CharField(
        max_length=20, choices=TenantStatus.choices, default=TenantStatus.DRAFT
    )
    publication_status = models.CharField(
        max_length=20, choices=PublicationStatus.choices, default=PublicationStatus.UNPUBLISHED
    )
    # Free text for now; becomes a reference to configurable tradition data later.
    tradition = models.CharField(max_length=100, blank=True)
    locality = models.CharField(max_length=120)
    state = models.CharField(max_length=80)
    country = models.CharField(max_length=2, default="IN")
    default_language = models.CharField(max_length=10, default="en", validators=[validate_language])
    timezone = models.CharField(max_length=64, default="Asia/Kolkata")
    status_reason = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    verified_at = models.DateTimeField(null=True, blank=True)
    published_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            # A site can only be public while the institution is verified.
            models.CheckConstraint(
                condition=~Q(publication_status=PublicationStatus.PUBLISHED)
                | Q(status=TenantStatus.VERIFIED),
                name="tenant_published_requires_verified",
            ),
        ]

    def __str__(self) -> str:
        return self.name

    @property
    def is_public(self) -> bool:
        return (
            self.status == TenantStatus.VERIFIED
            and self.publication_status == PublicationStatus.PUBLISHED
        )


class TenantSlugAlias(models.Model):
    """A former slug. Kept forever so old links redirect and the address cannot be
    claimed by a different tenant."""

    slug = models.CharField(max_length=63, unique=True, validators=[validate_tenant_slug])
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="slug_aliases")
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return self.slug


class TenantScopedManager(models.Manager):
    """Default manager for tenant-owned models: always filtered to the current tenant,
    and fails closed (raises) when no tenant context is active."""

    def get_queryset(self) -> models.QuerySet:
        from .context import require_current_tenant

        tenant = require_current_tenant()
        return super().get_queryset().filter(tenant_id=tenant.pk)


class TenantOwnedModel(models.Model):
    """Base class for every tenant-owned domain table.

    Defence in depth:
      * ``objects`` is scoped to the current tenant (application layer);
      * ``all_tenants`` is unscoped in Python but still subject to PostgreSQL RLS;
      * saves/deletes are refused outside a tenant context or across tenants;
      * each concrete subclass MUST enable RLS in a migration
        (``apps.core.db.enable_tenant_rls``) — enforced by tests/isolation.
    """

    tenant = models.ForeignKey(Tenant, on_delete=models.PROTECT, related_name="+", editable=False)

    all_tenants = models.Manager()
    objects = TenantScopedManager()

    class Meta:
        abstract = True
        default_manager_name = "objects"
        base_manager_name = "all_tenants"

    def save(self, *args: Any, **kwargs: Any) -> None:
        self._check_tenant_write()
        super().save(*args, **kwargs)

    def delete(self, *args: Any, **kwargs: Any) -> Any:
        self._check_tenant_write()
        return super().delete(*args, **kwargs)

    def _check_tenant_write(self) -> None:
        current = get_current_tenant()
        if current is None:
            raise TenantContextMissing(f"Writing {type(self).__name__} requires tenant_context()")
        if self.tenant_id is None:
            self.tenant = current
        elif self.tenant_id != current.pk:
            raise CrossTenantWriteError(
                f"{type(self).__name__} belongs to another tenant than the active context"
            )
