from django.db import migrations, models


def free_plans_get_one_hall(apps, schema_editor):  # type: ignore[no-untyped-def]
    Plan = apps.get_model("plans", "StoragePlan")
    Plan.objects.filter(monthly_price_paise=0).update(max_resources=1)


class Migration(migrations.Migration):
    dependencies = [("plans", "0003_allow_gateways")]

    operations = [
        migrations.AddField(
            model_name="storageplan",
            name="max_resources",
            field=models.PositiveSmallIntegerField(
                blank=True, null=True, verbose_name="halls / rooms offered (empty = no limit)"
            ),
        ),
        migrations.RunPython(free_plans_get_one_hall, migrations.RunPython.noop),
    ]
