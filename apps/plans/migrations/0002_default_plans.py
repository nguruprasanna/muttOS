"""Starting plans from the blueprint's commercial model. Editable at /platform/plans/."""

from django.db import migrations

MB = 1024 * 1024
GB = 1024 * MB

PLANS = [
    # code, name, ₹/month, server storage, largest file, video, default, order
    ("community", "Community (free)", 0, 2 * GB, 50 * MB, True, True, 1),
    ("basic", "Basic", 699, 25 * GB, 200 * MB, True, False, 2),
    ("pro", "Pro", 2499, 100 * GB, 200 * MB, True, False, 3),
]


def create(apps, schema_editor):
    StoragePlan = apps.get_model("plans", "StoragePlan")
    for code, name, rupees, quota, max_upload, video, default, order in PLANS:
        StoragePlan.objects.update_or_create(code=code, defaults={
            "name": name, "monthly_price_paise": rupees * 100, "storage_quota_bytes": quota,
            "max_upload_bytes": max_upload, "allow_video": video, "is_default": default,
            "sort_order": order})


class Migration(migrations.Migration):
    dependencies = [("plans", "0001_initial")]
    operations = [migrations.RunPython(create, migrations.RunPython.noop)]
