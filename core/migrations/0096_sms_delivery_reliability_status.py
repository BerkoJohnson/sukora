from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0095_roll_call_mark_idempotency"),
    ]

    operations = [
        migrations.AlterField(
            model_name="smsdelivery",
            name="status",
            field=models.CharField(
                choices=[
                    ("queued", "Queued"),
                    ("processing", "Processing"),
                    ("sent", "Sent"),
                    ("failed", "Failed"),
                    ("ambiguous", "Provider outcome uncertain"),
                    ("queue_failed", "Queue dispatch failed"),
                ],
                default="queued",
                max_length=15,
            ),
        ),
    ]
