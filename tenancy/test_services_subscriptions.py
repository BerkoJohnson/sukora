from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.test import SimpleTestCase

from tenancy.services.subscriptions import update_subscription


class OnboardingSubscriptionServiceTests(SimpleTestCase):
    @patch("tenancy.services.subscriptions.record_platform_event")
    @patch("tenancy.services.subscriptions.get_or_create_subscription")
    def test_onboarding_plan_defaults_allow_explicit_limit_overrides(
        self,
        get_subscription,
        record_event,
    ):
        subscription = SimpleNamespace(
            plan_tier="free",
            billing_cycle="termly",
            features={},
            save=Mock(),
        )
        tenant = SimpleNamespace(schema_name="north_senior_high")
        get_subscription.return_value = subscription

        result = update_subscription(
            tenant,
            operator="platform-owner",
            plan_tier="starter",
            apply_plan_defaults=True,
            billing_cycle="monthly",
            currency="GHS",
            feature_overrides={
                "max_students": 300,
                "max_staff": None,
            },
        )

        self.assertIs(result, subscription)
        self.assertEqual(subscription.plan_tier, "starter")
        self.assertEqual(subscription.billing_cycle, "monthly")
        self.assertEqual(subscription.currency, "GHS")
        self.assertTrue(subscription.features["roster_import"])
        self.assertTrue(subscription.features["boarding_management"])
        self.assertTrue(subscription.features["roll_call"])
        self.assertTrue(subscription.features["insights_reporting"])
        self.assertEqual(subscription.features["max_students"], 300)
        self.assertIsNone(subscription.features["max_staff"])
        subscription.save.assert_called_once()
        record_event.assert_called_once()

    @patch("tenancy.services.subscriptions.get_or_create_subscription")
    def test_unknown_feature_override_is_rejected(self, get_subscription):
        subscription = SimpleNamespace(
            plan_tier="starter",
            billing_cycle="termly",
            features={},
            save=Mock(),
        )
        get_subscription.return_value = subscription

        with self.assertRaisesMessage(
            ValueError,
            "Unsupported subscription feature override(s): unknown",
        ):
            update_subscription(
                SimpleNamespace(schema_name="north_senior_high"),
                operator="platform-owner",
                feature_overrides={"unknown": True},
            )

        subscription.save.assert_not_called()
