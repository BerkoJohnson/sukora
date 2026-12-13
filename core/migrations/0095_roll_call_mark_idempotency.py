import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0094_smsdelivery_message_length"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="RollCallMarkIdempotency",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                        help_text="Unique identifier generated automatically.",
                    ),
                ),
                (
                    "created_at",
                    models.DateTimeField(
                        auto_now_add=True,
                        help_text="Timestamp when this record was created.",
                    ),
                ),
                (
                    "updated_at",
                    models.DateTimeField(
                        auto_now=True,
                        help_text="Timestamp when this record was last modified.",
                    ),
                ),
                (
                    "operation_key",
                    models.CharField(
                        max_length=64,
                        help_text="SHA-256 digest of the client operation key.",
                    ),
                ),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("Unmarked", "Not yet verified"),
                            ("Present", "Present"),
                            ("Absent", "Absent - review required"),
                            ("On Exeat", "On Exeat (Excused Leave)"),
                            ("Infirmary", "Sick Bay / Infirmary"),
                            ("Activity", "Official Activity"),
                        ],
                        max_length=20,
                    ),
                ),
                ("remarks", models.CharField(blank=True, default="", max_length=200)),
                (
                    "actor",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="roll_call_mark_idempotency_records",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "entry",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="mark_idempotency_records",
                        to="core.rollcallentry",
                    ),
                ),
            ],
            options={
                "ordering": ["-created_at"],
            },
        ),
        migrations.AddConstraint(
            model_name="rollcallmarkidempotency",
            constraint=models.UniqueConstraint(
                fields=("entry", "operation_key"),
                name="unique_roll_call_mark_operation",
            ),
        ),
    ]
