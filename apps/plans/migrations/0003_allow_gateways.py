from django.db import migrations, models


def paid_plans_get_gateways(apps, schema_editor):  # type: ignore[no-untyped-def]
    Plan = apps.get_model("plans", "StoragePlan")
    Plan.objects.filter(monthly_price_paise__gt=0).update(allow_gateways=True)


class Migration(migrations.Migration):
    dependencies = [("plans", "0002_default_plans")]

    operations = [
        migrations.AddField(
            model_name="storageplan",
            name="allow_gateways",
            field=models.BooleanField(default=False, verbose_name="online payment gateways"),
        ),
        migrations.RunPython(paid_plans_get_gateways, migrations.RunPython.noop),
    ]
