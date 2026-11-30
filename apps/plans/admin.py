from django.contrib import admin

from .models import StoragePlan, TenantPlan


@admin.register(StoragePlan)
class StoragePlanAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "code",
        "monthly_price_paise",
        "storage_quota_bytes",
        "max_upload_bytes",
        "allow_video",
        "is_default",
        "is_active",
    )


@admin.register(TenantPlan)
class TenantPlanAdmin(admin.ModelAdmin):
    list_display = ("tenant", "plan", "valid_until", "assigned_at")
    raw_id_fields = ("tenant",)
