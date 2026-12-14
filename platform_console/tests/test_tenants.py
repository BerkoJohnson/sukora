from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase, override_settings
from django_pgschemas.schema import activate_public

from tenancy.models import Domain, PlanTier, Tenant, TenantSubscription


class PlatformRequestMarkerMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.is_platform_console = True
        return self.get_response(request)


@override_settings(
    ALLOWED_HOSTS=["platform.example.test"],
    PLATFORM_ADMIN_DOMAIN="platform.example.test",
    ROOT_URLCONF="schoolsystem.urls_platform",
    TENANCY_ENABLED=True,
    AUTHENTICATION_BACKENDS=[
        "django.contrib.auth.backends.ModelBackend",
    ],
    MIDDLEWARE=[
        "django.middleware.security.SecurityMiddleware",
        "django.contrib.sessions.middleware.SessionMiddleware",
        "django.middleware.common.CommonMiddleware",
        "django.middleware.csrf.CsrfViewMiddleware",
        "django.contrib.auth.middleware.AuthenticationMiddleware",
        "django.contrib.messages.middleware.MessageMiddleware",
        "platform_console.tests.test_tenants.PlatformRequestMarkerMiddleware",
    ],
)
class PlatformTenantManagementTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        activate_public()
        cls.tenant = Tenant.objects.create(
            name="North Senior High",
            schema_name="north_senior_high",
            is_active=False,
        )
        TenantSubscription.objects.create(
            tenant=cls.tenant,
            plan_tier=PlanTier.STANDARD,
        )
        cls.tenant_without_subscription = Tenant.objects.create(
            name="No Subscription School",
            schema_name="no_subscription_school",
            is_active=False,
        )
        activate_public()

    def setUp(self):
        activate_public()
        self.tenant.refresh_from_db()
        self.tenant_without_subscription.refresh_from_db()
        operator = get_user_model().objects.create_user(
            username="tenant-owner",
            password="a-strong-test-password",
        )
        operator.groups.add(Group.objects.create(name="platform_owner"))
        self.client.force_login(operator)

    def test_directory_and_detail_render(self):
        response = self.client.get(
            "/schools/",
            HTTP_HOST="platform.example.test",
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "North Senior High")

        response = self.client.get(
            "/schools/north_senior_high/",
            HTTP_HOST="platform.example.test",
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "north_senior_high")
        self.assertContains(response, "Backups")

    def test_add_domain_and_set_primary(self):
        response = self.client.post(
            "/schools/north_senior_high/domains/add/",
            {
                "domain": "North.Example.Test",
                "primary": "1",
                "confirmed": "1",
            },
            HTTP_HOST="platform.example.test",
        )
        self.assertEqual(response.status_code, 302)
        domain = Domain.objects.get(tenant=self.tenant)
        self.assertEqual(domain.domain, "north.example.test")
        self.assertTrue(domain.is_primary)
        self.assertTrue(domain.is_verified)

        alias = Domain.objects.create(
            tenant=self.tenant,
            domain="alias.example.test",
            is_verified=True,
        )
        response = self.client.post(
            "/schools/north_senior_high/domains/primary/",
            {"domain_id": alias.pk},
            HTTP_HOST="platform.example.test",
        )
        self.assertEqual(response.status_code, 302)
        alias.refresh_from_db()
        domain.refresh_from_db()
        self.assertTrue(alias.is_primary)
        self.assertFalse(domain.is_primary)

    def test_feature_limit_update_is_persisted(self):
        response = self.client.post(
            "/schools/north_senior_high/features/",
            {
                "boolean_features": ["roll_call", "academic_features"],
                "max_students": "1750",
                "max_staff": "50",
                "max_dormitories": "45",
                "max_sms_monthly": "5000",
            },
            HTTP_HOST="platform.example.test",
        )
        self.assertEqual(response.status_code, 302)
        subscription = TenantSubscription.objects.get(tenant=self.tenant)
        self.assertTrue(subscription.features["roll_call"])
        self.assertTrue(subscription.features["academic_features"])
        self.assertEqual(subscription.features["max_students"], 1750)

    def test_non_owner_can_read_tenant_but_cannot_change_it(self):
        tenant_without_subscription = self.tenant_without_subscription
        activate_public()
        operator = get_user_model().objects.create_user(
            username="support-read-only",
            password="a-strong-test-password",
        )
        operator.groups.add(Group.objects.create(name="platform_support"))
        self.client.force_login(operator)

        response = self.client.get(
            f"/schools/{tenant_without_subscription.schema_name}/",
            HTTP_HOST="platform.example.test",
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(
            TenantSubscription.objects.filter(tenant=tenant_without_subscription).exists()
        )

        response = self.client.post(
            f"/schools/{tenant_without_subscription.schema_name}/status/",
            {
                "is_active": "true",
                "schema_confirmation": tenant_without_subscription.schema_name,
            },
            HTTP_HOST="platform.example.test",
        )
        self.assertEqual(response.status_code, 403)
        tenant_without_subscription.refresh_from_db()
        self.assertFalse(tenant_without_subscription.is_active)
