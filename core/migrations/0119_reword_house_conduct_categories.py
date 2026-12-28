from django.db import migrations

# Every new school gets these, and KG to JHS schools have no dormitories or
# housemasters. Wording a school has changed itself is left alone.
NEW_WORDS = (
    (
        "truancy",
        "name",
        "Leaving class, dormitory, or school grounds without permission",
        "Leaving class, school or another assigned place without permission",
    ),
    (
        "inappropriate-language",
        "default_action",
        "Counsel and involve the housemaster or tutor",
        "Counsel and involve the staff member responsible for the student",
    ),
)


def reword(apps, schema_editor):
    DisciplinaryCode = apps.get_model("core", "DisciplinaryCode")
    for code, field, old, new in NEW_WORDS:
        DisciplinaryCode.objects.filter(code=code, **{field: old}).update(**{field: new})


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0118_exeat_moved_message"),
    ]

    operations = [
        migrations.RunPython(reword, migrations.RunPython.noop),
    ]
