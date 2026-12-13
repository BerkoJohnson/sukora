from django.db import migrations, models
import django.db.models.deletion


def backfill_term_periods(apps, schema_editor):
    AcademicTerm = apps.get_model("core", "AcademicTerm")
    AcademicPeriod = apps.get_model("core", "AcademicPeriod")

    for term in AcademicTerm.objects.select_related("academic_year").all().iterator():
        period_type = "semester" if term.term.startswith("SEM") else "term"
        name = {
            "1": "Term 1",
            "2": "Term 2",
            "3": "Term 3",
            "SEM1": "Semester 1",
            "SEM2": "Semester 2",
        }.get(term.term, term.term)
        if not name:
            name = term.term

        AcademicPeriod.objects.get_or_create(
            academic_year_id=term.academic_year_id,
            academic_term_id=term.pk,
            defaults={
                "name": name,
                "period_type": period_type,
                "start_date": term.start_date,
                "end_date": term.end_date,
                "applies_to_level": term.level,
                "is_active": True,
                "is_current": term.is_current,
            },
        )


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0060_seed_default_conduct_categories"),
    ]

    operations = [
        migrations.AddField(
            model_name="academicperiod",
            name="is_current",
            field=models.BooleanField(
                default=False,
                help_text="Use this period as the current term or semester.",
            ),
        ),
        migrations.AlterField(
            model_name="academicperiod",
            name="period_type",
            field=models.CharField(
                choices=[
                    ("term", "Term"),
                    ("semester", "Semester"),
                    ("mid_term_break", "Mid-Term Break"),
                    ("instructional", "Instructional / Class Period"),
                    ("examination", "Examination Period"),
                    ("holiday", "School Holiday"),
                    ("other_restriction", "Other Restricted Period"),
                ],
                max_length=20,
            ),
        ),
        migrations.RunPython(backfill_term_periods, migrations.RunPython.noop),
    ]
