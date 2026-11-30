from django.contrib import admin
from django.http import HttpRequest

from .models import Tenant, TenantSlugAlias


class AliasInline(admin.TabularInline):
    model = TenantSlugAlias
    extra = 0
    readonly_fields = ("slug", "created_at")
    can_delete = False


@admin.register(Tenant)
class TenantAdmin(admin.ModelAdmin):
    """Read-only overview. State changes must go through apps.tenants.services so they
    are authorized and audited; the admin is not a back door around that."""

    list_display = ("name", "primary_slug", "status", "publication_status", "locality", "state")
    list_filter = ("status", "publication_status", "state")
    search_fields = ("name", "primary_slug", "locality")
    inlines = [AliasInline]

    def has_change_permission(self, request: HttpRequest, obj: object = None) -> bool:
        return False

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: object = None) -> bool:
        return False
