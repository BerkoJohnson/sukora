# Generated for the teacher workspace absence reporting feature.
import uuid

from django.db import migrations, models


def seed_absent_from_class_category(apps, schema_editor):
    DisciplinaryCode = apps.get_model("core", "DisciplinaryCode")
    exists = DisciplinaryCode.objects.filter(
        models.Q(code="absent")
        | models.Q(code="absent-from-class")
        | models.Q(name__iexact="Absent from class")
    ).exists()
    if not exists:
        DisciplinaryCode.objects.create(
            id=uuid.uuid4(),
            code="absent",
            name="Absent from class",
            severity="Minor",
            default_action="Counsel the student and inform the house staff",
            description="Unexcused absence from an academic period or scheduled class.",
            is_active=True,
        )


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0071_teacher_incident_reviewer_role"),
    ]

    operations = [
        migrations.RunPython(seed_absent_from_class_category, migrations.RunPython.noop),
    ]
