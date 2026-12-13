from datetime import timedelta

from django.db import migrations, models
from django.utils import timezone


def expire_existing_tokens(apps, schema_editor):
    Student = apps.get_model("core", "Student")
    expiry = timezone.now() + timedelta(days=180)
    Student.objects.using(schema_editor.connection.alias).filter(
        public_token_expires_at__isnull=True
    ).update(public_token_expires_at=expiry)


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0063_unique_current_academic_year"),
    ]

    operations = [
        migrations.RunPython(
            expire_existing_tokens,
            migrations.RunPython.noop,
        ),
        migrations.AlterField(
            model_name="student",
            name="public_token_expires_at",
            field=models.DateTimeField(
                blank=True,
                help_text=(
                    "The public QR link stops working at this time. New tokens "
                    "use the configured finite lifetime."
                ),
                null=True,
            ),
        ),
    ]
