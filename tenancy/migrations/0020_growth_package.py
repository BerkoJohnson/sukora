"""Add the Growth package (Decision D32): up to 1,000 students for GH₵1,800 a term."""

from decimal import Decimal

from django.db import migrations, models


def seed_growth_package(apps, schema_editor):
    """Create the package and its included module groups; existing rows are kept."""
    db_alias = schema_editor.connection.alias
    SubscriptionPackageConfig = apps.get_model("tenancy", "SubscriptionPackageConfig")
    FeatureGroupDefinition = apps.get_model("tenancy", "FeatureGroupDefinition")
    FeatureGroupPrice = apps.get_model("tenancy", "FeatureGroupPrice")

    SubscriptionPackageConfig.objects.using(db_alias).get_or_create(
        plan_tier="growth",
        defaults={
            "name": "Growth",
            "base_student_capacity": 1000,
            "base_staff_capacity": None,
            "monthly_price": Decimal("700.00"),
            "termly_price": Decimal("1800.00"),
            "annual_price": Decimal("5130.00"),
            "priority_support_included": False,
            "priority_support_termly_price": Decimal("300.00"),
        },
    )
    for group in FeatureGroupDefinition.objects.using(db_alias).all():
        FeatureGroupPrice.objects.using(db_alias).get_or_create(
            feature_group=group,
            plan_tier="growth",
            defaults={
                "is_included": True,
                "termly_price": Decimal("0.00"),
                "monthly_price": Decimal("0.00"),
            },
        )


class Migration(migrations.Migration):

    dependencies = [
        ("tenancy", "0019_option_a_commercial_catalog"),
    ]

    operations = [
        migrations.AlterField(
            model_name="featuregroupprice",
            name="plan_tier",
            field=models.CharField(
                choices=[
                    ("free", "Free / Trial"),
                    ("starter", "Starter (Essential)"),
                    ("growth", "Growth"),
                    ("standard", "Standard (Recommended)"),
                    ("premium", "Premium (Advanced)"),
                    ("pilot", "Pilot (Atebubu SHS)"),
                    ("enterprise", "Enterprise"),
                ],
                max_length=20,
            ),
        ),
        migrations.AlterField(
            model_name="subscriptionpackageconfig",
            name="plan_tier",
            field=models.CharField(
                choices=[
                    ("free", "Free / Trial"),
                    ("starter", "Starter (Essential)"),
                    ("growth", "Growth"),
                    ("standard", "Standard (Recommended)"),
                    ("premium", "Premium (Advanced)"),
                    ("pilot", "Pilot (Atebubu SHS)"),
                    ("enterprise", "Enterprise"),
                ],
                max_length=20,
                unique=True,
            ),
        ),
        migrations.AlterField(
            model_name="tenantsubscription",
            name="plan_tier",
            field=models.CharField(
                choices=[
                    ("free", "Free / Trial"),
                    ("starter", "Starter (Essential)"),
                    ("growth", "Growth"),
                    ("standard", "Standard (Recommended)"),
                    ("premium", "Premium (Advanced)"),
                    ("pilot", "Pilot (Atebubu SHS)"),
                    ("enterprise", "Enterprise"),
                ],
                default="free",
                help_text="Current commercial subscription plan tier.",
                max_length=20,
            ),
        ),
        migrations.AlterField(
            model_name="tenantsubscription",
            name="priority_support_enabled",
            field=models.BooleanField(
                default=False,
                help_text="Whether recurring Priority Support (GH₵300/term on Starter/Growth/Standard; included on Premium) is active.",
            ),
        ),
        migrations.RunPython(seed_growth_package, migrations.RunPython.noop),
    ]
