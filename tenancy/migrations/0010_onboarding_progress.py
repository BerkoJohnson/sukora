from django.db import migrations, models


def backfill_onboarding_progress(apps, schema_editor):
    OnboardingSession = apps.get_model("tenancy", "OnboardingSession")
    database = schema_editor.connection.alias
    calendar_fields = (
        "academic_year_start",
        "academic_year_end",
        "term",
        "term_start",
        "term_end",
    )

    sessions = OnboardingSession.objects.using(database).select_related(
        "job",
        "tenant",
    )
    for session in sessions.iterator():
        data = session.step_data if isinstance(session.step_data, dict) else {}
        completed_step = min(max(session.current_step - 1, 0), 4)
        job = session.job
        job_succeeded = job is not None and job.status == "succeeded"

        if job_succeeded:
            completed_step = 5
            if "create_admin" in data:
                completed_step = 6
                if all(field in data for field in calendar_fields):
                    completed_step = 7
                    if "skip_structure" in data and "structure" in data:
                        completed_step = 8
                        if (
                            "skip_roster" in data
                            or "roster_imported_count" in data
                        ):
                            completed_step = 9

        if session.status == "completed":
            if session.tenant_id and session.tenant.is_active:
                completed_step = 10
            else:
                session.status = "in_progress"
        elif session.status == "provisioning" and job_succeeded:
            session.status = "in_progress"

        session.completed_step = completed_step
        session.current_step = min(completed_step + 1, 10)
        if session.status == "completed":
            session.current_step = 10
        session.save(
            using=database,
            update_fields=("completed_step", "current_step", "status"),
        )


class Migration(migrations.Migration):

    dependencies = [
        ("tenancy", "0009_tenantinvoice_due_date"),
    ]

    operations = [
        migrations.AddField(
            model_name="onboardingsession",
            name="completed_step",
            field=models.PositiveSmallIntegerField(default=0),
        ),
        migrations.AlterField(
            model_name="onboardingsession",
            name="status",
            field=models.CharField(
                choices=[
                    ("draft", "Draft"),
                    ("ready", "Ready"),
                    ("provisioning", "Provisioning"),
                    ("in_progress", "In progress"),
                    ("completed", "Completed"),
                    ("cancelled", "Cancelled"),
                ],
                db_index=True,
                default="draft",
                max_length=20,
            ),
        ),
        migrations.RunPython(
            backfill_onboarding_progress,
            migrations.RunPython.noop,
        ),
    ]
