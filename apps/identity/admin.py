from django.contrib import admin

from .models import User


@admin.register(User)
class UserAdmin(admin.ModelAdmin):
    list_display = ("__str__", "email", "phone", "platform_role", "is_active", "date_joined")
    list_filter = ("platform_role", "is_active", "is_staff")
    search_fields = ("email", "phone", "first_name", "last_name")
    readonly_fields = ("id", "date_joined", "last_login", "password")
    exclude = ("groups", "user_permissions")
    # TenantMembership is tenant-owned (RLS) and is managed through tenant services,
    # never through the global admin.
