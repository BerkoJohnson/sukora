from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from tenancy.models import PlatformAuditLog, TenantSubscription
from tenancy.services.support_access import (
    generate_support_token,
    revoke_support_token,
    support_token_status,
    verify_support_token,
)
from tenancy.testing import create_public_tenant


class SupportAccessServiceTests(TestCase):
    def setUp(self):
        self.tenant = create_public_tenant(
            self,
            name="Support Test School",
            schema_name="support_test_school",
            is_active=True,
        )
        self.subscription = TenantSubscription.objects.create(tenant=self.tenant)

    def test_generate_verify_and_revoke_support_token(self):
        generated = generate_support_token(
            self.tenant,
            ttl_hours=2,
            reason="Investigate delivery",
            operator="support-user",
        )
        self.subscription.refresh_from_db()
        self.assertNotEqual(generated["token"], self.subscription.support_token_hash)
        self.assertTrue(self.subscription.is_support_token_valid)

        verified = verify_support_token(
            self.tenant,
            generated["token"],
            operator="support-user",
        )
        self.assertTrue(verified["verified"])

        revoke_support_token(
            self.tenant,
            reason="Resolved",
            operator="support-user",
        )
        self.subscription.refresh_from_db()
        self.assertFalse(self.subscription.is_support_token_valid)
        self.assertEqual(
            PlatformAuditLog.objects.filter(
                tenant_schema=self.tenant.schema_name,
                action__startswith="support_token_",
            ).count(),
            3,
        )

    def test_invalid_or_expired_tokens_are_audited(self):
        generated = generate_support_token(
            self.tenant,
            ttl_hours=1,
            reason="Test",
            operator="support-user",
        )
        with self.assertRaisesMessage(ValueError, "Candidate token did not match"):
            verify_support_token(
                self.tenant,
                "not-the-token",
                operator="support-user",
            )

        self.subscription.support_token_expires_at = timezone.now() - timedelta(
            minutes=1
        )
        self.subscription.save(update_fields=["support_token_expires_at"])
        with self.assertRaisesMessage(ValueError, "Support token has expired"):
            verify_support_token(
                self.tenant,
                generated["token"],
                operator="support-user",
            )

        status = support_token_status(self.tenant)
        self.assertFalse(status["is_token_active"])
        self.assertEqual(
            PlatformAuditLog.objects.filter(
                action="support_token_verify_failed",
                tenant_schema=self.tenant.schema_name,
            ).count(),
            2,
        )
