from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0070_teacher_conduct"),
    ]

    operations = [
        migrations.AddField(
            model_name="teacherincidentreport",
            name="reviewed_by_role_snapshot",
            field=models.CharField(blank=True, default="", max_length=30),
        ),
    ]
