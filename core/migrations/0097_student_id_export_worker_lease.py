from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0096_sms_delivery_reliability_status"),
    ]

    operations = [
        migrations.AddField(
            model_name="studentidexport",
            name="worker_id",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
        migrations.AddField(
            model_name="studentidexport",
            name="lease_expires_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
