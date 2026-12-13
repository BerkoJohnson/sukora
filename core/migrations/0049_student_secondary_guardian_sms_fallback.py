from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0048_group_sms_form_scopes"),
    ]

    operations = [
        migrations.AddField(
            model_name="student",
            name="secondary_guardian",
            field=models.ForeignKey(
                blank=True,
                help_text=(
                    "Optional second parent or guardian contacted if the "
                    "primary cannot be reached."
                ),
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="secondary_dependents",
                to="core.guardian",
            ),
        ),
        migrations.AddField(
            model_name="smsdelivery",
            name="fallback_for",
            field=models.OneToOneField(
                blank=True,
                help_text=(
                    "Original delivery that failed before this guardian "
                    "fallback was sent."
                ),
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="fallback_delivery",
                to="core.smsdelivery",
            ),
        ),
    ]
