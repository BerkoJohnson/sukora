from django.db import migrations, models
import django.db.models.deletion


def migrate_gender_scopes_to_dormitories(apps, schema_editor):
    UserProfile = apps.get_model("core", "UserProfile")
    HouseMaster = apps.get_model("core", "HouseMaster")
    Dormitory = apps.get_model("core", "Dormitory")

    for profile in UserProfile.objects.iterator():
        housemaster = HouseMaster.objects.filter(user_id=profile.user_id).first()
        if housemaster and housemaster.assigned_dormitory_id:
            profile.roll_call_dormitories.add(housemaster.assigned_dormitory_id)
            continue
        house_id = housemaster.house_id if housemaster else None
        if not house_id:
            continue

        dormitories = Dormitory.objects.filter(house_id=house_id)
        if profile.roll_call_gender_scope in ("M", "F"):
            dormitories = dormitories.filter(
                gender=profile.roll_call_gender_scope
            )
        profile.roll_call_dormitories.add(*dormitories.values_list("pk", flat=True))


def migrate_dormitories_to_gender_scope(apps, schema_editor):
    UserProfile = apps.get_model("core", "UserProfile")
    for profile in UserProfile.objects.iterator():
        genders = set(
            profile.roll_call_dormitories.values_list("gender", flat=True)
        )
        profile.roll_call_gender_scope = (
            genders.pop() if len(genders) == 1 else "B"
        )
        profile.save(update_fields=["roll_call_gender_scope"])


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0066_roll_call_gender_scope"),
    ]

    operations = [
        migrations.AddField(
            model_name="userprofile",
            name="roll_call_dormitories",
            field=models.ManyToManyField(
                blank=True,
                help_text="Dormitories this account may access for roll call.",
                related_name="roll_call_staff",
                to="core.dormitory",
            ),
        ),
        migrations.RunPython(
            migrate_gender_scopes_to_dormitories,
            migrate_dormitories_to_gender_scope,
        ),
        migrations.RemoveField(
            model_name="userprofile",
            name="roll_call_gender_scope",
        ),
        migrations.AlterField(
            model_name="rollcallsession",
            name="gender",
            field=models.CharField(
                blank=True,
                choices=[("M", "Boys Dormitory"), ("F", "Girls Dormitory")],
                help_text="Dormitory gender snapshot; blank on legacy sessions.",
                max_length=1,
                null=True,
            ),
        ),
        migrations.AlterField(
            model_name="rollcallsession",
            name="dormitory",
            field=models.ForeignKey(
                blank=True,
                help_text=(
                    "Dormitory block covered by this session; blank is retained "
                    "for legacy records."
                ),
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="roll_call_sessions",
                to="core.dormitory",
            ),
        ),
        migrations.RemoveConstraint(
            model_name="rollcallsession",
            name="unique_in_progress_roll_call_gender_dorm",
        ),
        migrations.RemoveConstraint(
            model_name="rollcallsession",
            name="unique_in_progress_roll_call_legacy_dorm",
        ),
        migrations.AddConstraint(
            model_name="rollcallsession",
            constraint=models.UniqueConstraint(
                condition=models.Q(
                    ("dormitory__isnull", False),
                    ("status", "In Progress"),
                ),
                fields=("house", "dormitory", "session_type", "date"),
                name="unique_in_progress_roll_call_dormitory",
            ),
        ),
    ]
