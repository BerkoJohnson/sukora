from datetime import date
from importlib import import_module
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase

from tenancy.models import OnboardingSession, OnboardingStatus, Tenant
from tenancy.services.onboarding import (
    apply_onboarding_step,
    process_onboarding_roster,
    provision_onboarding_session,
    save_onboarding_step,
)
from tenancy.services.school_setup import _generated_class_group_names


class OnboardingProvisioningServiceTests(SimpleTestCase):
    def test_class_group_names_use_programme_code_and_optional_divisions(self):
        self.assertEqual(
            _generated_class_group_names(
                form_level="1",
                programme_code="AS",
                divisions=1,
            ),
            ["1AS"],
        )
        self.assertEqual(
            _generated_class_group_names(
                form_level="1",
                programme_code="AS",
                divisions=2,
            ),
            ["1AS1", "1AS2"],
        )

    def test_progress_migration_reopens_incomplete_completed_session(self):
        session = SimpleNamespace(
            current_step=10,
            completed_step=0,
            status="completed",
            tenant_id=17,
            tenant=SimpleNamespace(is_active=False),
            job=SimpleNamespace(status="succeeded"),
            step_data={
                "school_name": "Kajaji",
                "schema_name": "kajaji_shs",
                "domain": "kajaji.example.test",
            },
            save=Mock(),
        )
        sessions = Mock()
        sessions.using.return_value.select_related.return_value.iterator.return_value = [
            session
        ]
        session_model = SimpleNamespace(objects=sessions)
        apps = Mock()
        apps.get_model.return_value = session_model
        schema_editor = SimpleNamespace(connection=SimpleNamespace(alias="default"))
        migration = import_module("tenancy.migrations.0010_onboarding_progress")

        migration.backfill_onboarding_progress(apps, schema_editor)

        self.assertEqual(session.status, OnboardingStatus.IN_PROGRESS)
        self.assertEqual(session.completed_step, 5)
        self.assertEqual(session.current_step, 6)
        session.save.assert_called_once()

    def test_saving_a_step_advances_completed_progress(self):
        session = OnboardingSession(current_step=1, completed_step=0)
        session.save = Mock()

        save_onboarding_step(
            session,
            step=1,
            values={"school_name": "North Senior High"},
        )

        self.assertEqual(session.completed_step, 1)
        self.assertEqual(session.current_step, 2)
        session.save.assert_called_once()

    def test_saving_a_later_step_before_its_prerequisite_is_rejected(self):
        session = OnboardingSession(current_step=1, completed_step=0)
        session.save = Mock()

        with self.assertRaisesMessage(
            ValidationError,
            "Complete each onboarding step in order",
        ):
            save_onboarding_step(session, step=2, values={"domain": "north.test"})

        self.assertEqual(session.completed_step, 0)
        session.save.assert_not_called()

    def test_saving_preview_data_does_not_complete_the_step(self):
        session = OnboardingSession(current_step=9, completed_step=8)
        session.save = Mock()

        save_onboarding_step(
            session,
            step=9,
            values={"roster_preview_sha256": "preview-hash"},
            complete_step=False,
        )

        self.assertEqual(session.current_step, 9)
        self.assertEqual(session.completed_step, 8)
        self.assertEqual(session.step_data["roster_preview_sha256"], "preview-hash")

    def test_completed_session_is_rejected_without_mutation(self):
        session = OnboardingSession(
            current_step=10,
            status=OnboardingStatus.COMPLETED,
            step_data={"school_name": "North Senior High"},
        )
        session.save = Mock()

        with self.assertRaisesMessage(
            ValidationError,
            "A completed onboarding session cannot be changed.",
        ):
            save_onboarding_step(
                session,
                step=10,
                values={"school_name": "Changed name"},
            )

        self.assertEqual(session.current_step, 10)
        self.assertEqual(session.step_data, {"school_name": "North Senior High"})
        session.save.assert_not_called()

    @patch("tenancy.services.onboarding.update_subscription")
    @patch("tenancy.services.onboarding.provision_tenant")
    def test_provisioning_advances_to_admin_step_without_completing(
        self,
        provision_tenant,
        update_subscription,
    ):
        tenant = Tenant(
            pk=17,
            name="North Senior High",
            schema_name="north_senior_high",
        )
        provision_tenant.return_value = tenant
        session = OnboardingSession(
            step_data={
                "school_name": "North Senior High",
                "schema_name": "north_senior_high",
                "domain": "north.example.test",
                "plan_tier": "starter",
                "billing_cycle": "monthly",
                "currency": "GHS",
                "max_students": 300,
            },
            status=OnboardingStatus.READY,
            current_step=4,
        )
        session.save = Mock()

        result = provision_onboarding_session(
            session,
            operator="platform-owner",
        )

        self.assertIs(result, tenant)
        self.assertEqual(session.status, OnboardingStatus.PROVISIONING)
        self.assertEqual(session.current_step, 6)
        update_subscription.assert_called_once_with(
            tenant,
            operator="platform-owner",
            plan_tier="starter",
            apply_plan_defaults=True,
            billing_cycle="monthly",
            currency="GHS",
            extra_student_blocks=0,
            priority_support_enabled=False,
            subscription_start=None,
            subscription_end=None,
            custom_base_price=None,
            custom_student_capacity=None,
            custom_staff_capacity=None,
            enterprise_contract_ref=None,
            feature_overrides={
                "max_students": 300,
            },
        )

    @patch("tenancy.services.onboarding.revoke_feature_entitlement")
    @patch("tenancy.services.onboarding.update_subscription")
    @patch("tenancy.services.onboarding.provision_tenant")
    def test_provisioning_revokes_unchecked_included_modules_for_day_school(
        self,
        provision_tenant,
        _update_subscription,
        revoke_entitlement,
    ):
        tenant = Tenant(
            pk=18,
            name="Day Senior High",
            schema_name="day_senior_high",
        )
        provision_tenant.return_value = tenant
        session = OnboardingSession(
            step_data={
                "school_name": "Day Senior High",
                "schema_name": "day_senior_high",
                "domain": "day.example.test",
                "plan_tier": "starter",
                "billing_cycle": "monthly",
                "currency": "GHS",
                "addon_features": [
                    "student_identity",
                    "movement_safety",
                    "student_welfare",
                    "guardian_communication",
                    "insights_reporting",
                ],
            },
            status=OnboardingStatus.READY,
            current_step=4,
        )
        session.save = Mock()

        provision_onboarding_session(session, operator="platform-owner")

        revoke_entitlement.assert_called_once_with(
            tenant,
            feature_group_key="boarding_management",
            operator="platform-owner",
            reason="Deselected during school onboarding wizard",
        )

    @patch("tenancy.services.onboarding.create_tenant_administrator")
    @patch("tenancy.services.onboarding.save_onboarding_calendar")
    @patch("tenancy.services.onboarding.create_onboarding_structure")
    @patch("tenancy.services.onboarding.set_tenant_status")
    def test_later_step_actions_use_the_submitted_values(
        self,
        set_tenant_status,
        create_structure,
        save_calendar,
        create_admin,
    ):
        tenant = MagicMock()
        tenant.schema_name = "north_senior_high"
        session = SimpleNamespace(tenant=tenant)
        structure = {
            "houses": [{"name": "North House"}],
            "dormitories": [],
            "rooms": [],
            "programmes": [],
            "class_groups": [],
        }

        apply_onboarding_step(
            session,
            step=6,
            values={
                "create_admin": True,
                "username": "north-admin",
                "email": "admin@example.test",
                "first_name": "North",
                "last_name": "Admin",
            },
            operator="platform-owner",
        )
        apply_onboarding_step(
            session,
            step=7,
            values={
                "academic_year_start": date(2026, 1, 1),
                "academic_year_end": date(2026, 12, 31),
                "term": "1",
                "term_start": date(2026, 1, 1),
                "term_end": date(2026, 4, 30),
            },
            operator="platform-owner",
        )
        apply_onboarding_step(
            session,
            step=8,
            values={"structure": structure},
            operator="platform-owner",
        )
        apply_onboarding_step(
            session,
            step=10,
            values={"activate_after_ready": True},
            operator="platform-owner",
        )

        create_admin.assert_called_once_with(
            schema_name="north_senior_high",
            username="north-admin",
            email="admin@example.test",
            first_name="North",
            last_name="Admin",
        )
        save_calendar.assert_called_once()
        create_structure.assert_called_once_with(**structure)
        set_tenant_status.assert_called_once_with(
            tenant,
            is_active=True,
            operator="platform-owner",
        )

    @patch("tenancy.services.onboarding.set_tenant_status")
    @patch("tenancy.services.onboarding.validate_tenant_activation")
    def test_readiness_is_validated_when_activation_is_deferred(
        self,
        validate_activation,
        set_tenant_status,
    ):
        tenant = MagicMock()
        session = SimpleNamespace(tenant=tenant)

        apply_onboarding_step(
            session,
            step=10,
            values={"activate_after_ready": False},
            operator="platform-owner",
        )

        validate_activation.assert_called_once_with(tenant)
        set_tenant_status.assert_not_called()

    @patch("tenancy.services.onboarding.commit_tenant_roster")
    @patch("tenancy.services.onboarding.preview_tenant_roster")
    def test_roster_commit_only_runs_after_validation(
        self,
        preview_roster,
        commit_roster,
    ):
        tenant = MagicMock()
        session = SimpleNamespace(tenant=tenant)
        validation = SimpleNamespace(
            is_valid=True,
            errors=[],
        )
        preview_roster.return_value = validation
        commit_roster.return_value = (2, [])
        uploaded_file = Mock()

        preview_result = process_onboarding_roster(
            session,
            uploaded_file,
        )
        commit_result = process_onboarding_roster(
            session,
            uploaded_file,
            commit=True,
        )

        self.assertEqual(preview_result, (validation, 0, []))
        self.assertEqual(commit_result, (validation, 2, []))
        self.assertEqual(preview_roster.call_count, 2)
        commit_roster.assert_called_once_with(validation)

    @patch("tenancy.services.onboarding.commit_tenant_roster")
    @patch("tenancy.services.onboarding.preview_tenant_roster")
    def test_invalid_roster_is_never_committed(
        self,
        preview_roster,
        commit_roster,
    ):
        tenant = MagicMock()
        session = SimpleNamespace(tenant=tenant)
        validation = SimpleNamespace(
            is_valid=False,
            errors=["Roster has invalid rows."],
        )
        preview_roster.return_value = validation

        result = process_onboarding_roster(
            session,
            Mock(),
            commit=True,
        )

        self.assertEqual(
            result,
            (validation, 0, ["Roster has invalid rows."]),
        )
        commit_roster.assert_not_called()


from django.test import TestCase as _OnboardingTestCase


class OnboardingQuotePreviewTests(_OnboardingTestCase):
    def test_preview_onboarding_quote_applies_annual_discount(self):
        from decimal import Decimal
        from django_pgschemas.schema import activate_public
        from tenancy.services.onboarding import preview_onboarding_quote

        activate_public()
        quote = preview_onboarding_quote(
            {
                "plan_tier": "starter",
                "billing_cycle": "annual",
                "addon_features": ["boarding_management"],
                "extra_student_blocks": 1,
                "priority_support_enabled": False,
            }
        )
        # Under Option A: Starter annual (900*3 = 2700) + 1 extra block (200*3 = 600) + included module (0)
        # Gross = 3300.00 -> 5% discount = 165.00 -> Net = 3135.00
        self.assertEqual(quote["gross_total"], Decimal("3300.00"))
        self.assertEqual(quote["discount_amount"], Decimal("165.00"))
        self.assertEqual(quote["net_total"], Decimal("3135.00"))
        self.assertFalse(quote["taxable"])

    def test_quote_and_first_invoice_show_the_same_price(self):
        from datetime import date
        from decimal import Decimal

        from django_pgschemas.schema import activate_public

        from tenancy.models import (
            PlanTier,
            SubscriptionPackageConfig,
            TenantSubscription,
        )
        from tenancy.services.invoicing import calculate_three_pillar_charges
        from tenancy.services.onboarding import preview_onboarding_quote
        from tenancy.services.subscriptions import update_subscription
        from tenancy.testing import create_public_tenant

        activate_public()
        SubscriptionPackageConfig.objects.update_or_create(
            plan_tier=PlanTier.STARTER,
            defaults={
                "name": "Starter",
                "termly_price": Decimal("950.00"),
                "annual_price": Decimal("2500.00"),
                "extra_student_block_termly_price": Decimal("250.00"),
                "priority_support_termly_price": Decimal("350.00"),
                "is_active": True,
            },
        )
        tenant = create_public_tenant(
            self, name="Quote School", schema_name="quote_school"
        )
        for step in (
            {"plan_tier": "starter", "billing_cycle": "termly",
             "extra_student_blocks": 2, "priority_support_enabled": True},
            {"plan_tier": "starter", "billing_cycle": "annual",
             "extra_student_blocks": 1, "priority_support_enabled": True},
            {"plan_tier": "pilot", "billing_cycle": "termly"},
            {"plan_tier": "enterprise", "billing_cycle": "annual",
             "custom_base_price": "4000"},
        ):
            with self.subTest(step=step):
                TenantSubscription.objects.filter(tenant=tenant).delete()
                tenant = type(tenant).objects.get(pk=tenant.pk)
                subscription = update_subscription(
                    tenant,
                    operator="test",
                    plan_tier=step["plan_tier"],
                    billing_cycle=step["billing_cycle"],
                    extra_student_blocks=step.get("extra_student_blocks", 0),
                    priority_support_enabled=step.get("priority_support_enabled", False),
                    custom_base_price=(
                        Decimal(step["custom_base_price"])
                        if "custom_base_price" in step
                        else None
                    ),
                )
                charges = calculate_three_pillar_charges(
                    tenant, subscription, date(2027, 1, 1), date(2027, 4, 30)
                )
                quote = preview_onboarding_quote(step)
                self.assertGreater(quote["net_total"], 0)
                self.assertEqual(quote["net_total"], charges["subtotal"])
                self.assertEqual(quote["discount_amount"], charges["discount_amount"])

    def test_enterprise_quote_waits_for_the_agreed_price(self):
        from tenancy.services.onboarding import preview_onboarding_quote

        quote = preview_onboarding_quote({"plan_tier": "enterprise"})
        self.assertEqual((quote["lines"], quote["net_total"]), ([], 0))
