from django.db import migrations, models


def keep_latest_current_year(apps, schema_editor):
    AcademicYear = apps.get_model("core", "AcademicYear")
    manager = AcademicYear.objects.using(schema_editor.connection.alias)
    active_years = list(
        manager.filter(is_current=True)
        .order_by("-start_date", "-created_at", "-pk")
        .values_list("pk", flat=True)
    )
    if len(active_years) > 1:
        manager.filter(pk__in=active_years[1:]).update(is_current=False)


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0062_alter_auditevent_action"),
    ]

    operations = [
        migrations.RunPython(
            keep_latest_current_year,
            migrations.RunPython.noop,
        ),
        migrations.AddConstraint(
            model_name="academicyear",
            constraint=models.UniqueConstraint(
                fields=("is_current",),
                condition=models.Q(("is_current", True)),
                name="unique_current_academic_year",
            ),
        ),
    ]
