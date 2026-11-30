from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("identity", "0002_membership_rls")]

    operations = [
        migrations.RenameField("user", "display_name", "first_name"),
        migrations.AlterField(
            "user", "first_name", models.CharField(blank=True, max_length=150, verbose_name="name")
        ),
        migrations.AddField(
            "user",
            "last_name",
            models.CharField(blank=True, max_length=150, verbose_name="family name"),
        ),
    ]
