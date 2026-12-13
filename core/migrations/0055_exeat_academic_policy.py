import uuid

from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


def seed_categories(apps, schema_editor):
    ExeatCategory = apps.get_model("core", "ExeatCategory")
    defaults = [
        ("medical", "Medical", "Medical", True, ["medical"]),
        ("town", "Town Day", "Town", False, []),
        ("weekend", "Weekend", "Weekend", False, []),
        ("emergency", "Emergency", "Emergency", True, []),
        ("vacation", "End of Term / Vacation", "Vacation", False, []),
        ("academic_activity", "Academic Activity", "", True, ["teacher"]),
        ("other", "Other Authorized", "", True, []),
    ]
    for code, name, legacy_type, allows_override, roles in defaults:
        ExeatCategory.objects.update_or_create(
            code=code,
            defaults={
                "name": name,
                "legacy_exeat_type": legacy_type,
                "allows_restricted_override": allows_override,
                "required_confirmation_roles": roles,
                "maximum_duration_hours": 72,
                "guardian_consent_required": code in ("medical", "emergency"),
                "is_active": True,
            },
        )


def backfill_categories(apps, schema_editor):
    Exeat = apps.get_model("core", "Exeat")
    ExeatCategory = apps.get_model("core", "ExeatCategory")
    mapping = {
        "Medical": "medical",
        "Town": "town",
        "Weekend": "weekend",
        "Emergency": "emergency",
        "Vacation": "vacation",
    }
    categories = {category.code: category for category in ExeatCategory.objects.all()}
    for exeat in Exeat.objects.filter(category__isnull=True).iterator():
        category = categories.get(mapping.get(exeat.exeat_type, "other"))
        if category:
            exeat.category_id = category.pk
            exeat.save(update_fields=["category"])


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0054_actor_name_snapshots"),
    ]

    operations = [
        migrations.CreateModel(
            name="ExeatCategory",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("code", models.CharField(max_length=40, unique=True)),
                ("name", models.CharField(max_length=100)),
                ("description", models.TextField(blank=True)),
                ("legacy_exeat_type", models.CharField(blank=True, help_text="Optional legacy Exeat.exeat_type value to map to this category.", max_length=20)),
                ("allows_restricted_override", models.BooleanField(default=False, help_text="If enabled, the category may use an authorized exception.")),
                ("required_confirmation_roles", models.JSONField(blank=True, default=list, help_text="Configured staff confirmation roles or labels required for exceptions.")),
                ("maximum_duration_hours", models.PositiveIntegerField(default=72, help_text="Maximum requested duration for this category.")),
                ("guardian_consent_required", models.BooleanField(default=False)),
                ("is_active", models.BooleanField(db_index=True, default=True)),
            ],
            options={"ordering": ["name"], "verbose_name": "Exeat Category", "verbose_name_plural": "Exeat Categories"},
        ),
        migrations.CreateModel(
            name="AcademicPeriod",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("name", models.CharField(max_length=100)),
                ("period_type", models.CharField(choices=[("mid_term_break", "Mid-Term Break"), ("instructional", "Instructional / Class Period"), ("examination", "Examination Period"), ("holiday", "School Holiday"), ("other_restriction", "Other Restricted Period")], max_length=20)),
                ("start_date", models.DateField()),
                ("end_date", models.DateField()),
                ("applies_to_level", models.CharField(choices=[("ALL", "All Forms (Single Track)"), ("SHS1", "SHS 1"), ("SHS2", "SHS 2"), ("SHS3", "SHS 3")], default="ALL", max_length=10)),
                ("is_active", models.BooleanField(db_index=True, default=True)),
                ("academic_year", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="academic_periods", to="core.academicyear")),
                ("academic_term", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name="academic_periods", to="core.academicterm")),
            ],
            options={"ordering": ["start_date", "name"], "verbose_name": "Academic Period", "verbose_name_plural": "Academic Periods"},
        ),
        migrations.RunPython(seed_categories, migrations.RunPython.noop),
        migrations.AddField(
            model_name="exeat",
            name="category",
            field=models.ForeignKey(blank=True, help_text="Optional configurable category. Legacy exeat_type remains for compatibility.", null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="exeats", to="core.exeatcategory"),
        ),
        migrations.AddField(
            model_name="exeat",
            name="policy_override_reason",
            field=models.TextField(blank=True, help_text="Required explanation when an authorized exception overrides a restricted period."),
        ),
        migrations.AddField(
            model_name="exeat",
            name="policy_evaluation",
            field=models.JSONField(blank=True, default=dict, help_text="Last evaluated category and academic-period restriction result."),
        ),
        migrations.RunPython(backfill_categories, migrations.RunPython.noop),
        migrations.CreateModel(
            name="ExeatConfirmation",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("confirmation_type", models.CharField(max_length=40)),
                ("status", models.CharField(choices=[("pending", "Pending"), ("confirmed", "Confirmed"), ("declined", "Declined"), ("expired", "Expired"), ("not_required", "Not Required")], default="pending", max_length=12)),
                ("requested_role", models.CharField(blank=True, max_length=30)),
                ("confirmed_at", models.DateTimeField(blank=True, null=True)),
                ("notes", models.TextField(blank=True)),
                ("confirmed_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="exeat_confirmations", to=settings.AUTH_USER_MODEL)),
                ("exeat", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="confirmations", to="core.exeat")),
            ],
            options={"ordering": ["-created_at"]},
        ),
        migrations.AddConstraint(
            model_name="exeatconfirmation",
            constraint=models.UniqueConstraint(fields=("exeat", "confirmation_type"), name="unique_exeat_confirmation_type"),
        ),
        migrations.AddIndex(
            model_name="academicperiod",
            index=models.Index(fields=["period_type", "start_date", "end_date"], name="core_academ_period_2f1b5d_idx"),
        ),
    ]
