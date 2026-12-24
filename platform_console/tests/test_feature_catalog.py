from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase, override_settings
from django.utils.html import escape
from django_pgschemas.schema import activate_public

from tenancy.entitlements import CANONICAL_FEATURE_GROUPS
from tenancy.models import FeatureGroupDefinition, PlatformAuditLog
from tenancy.services.feature_catalog import CANONICAL_FEATURE_CATALOG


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
    AUTHENTICATION_BACKENDS=["django.contrib.auth.backends.ModelBackend"],
    MIDDLEWARE=[
        "django.middleware.security.SecurityMiddleware",
        "django.contrib.sessions.middleware.SessionMiddleware",
        "django.middleware.common.CommonMiddleware",
        "django.middleware.csrf.CsrfViewMiddleware",
        "django.contrib.auth.middleware.AuthenticationMiddleware",
        "django.contrib.messages.middleware.MessageMiddleware",
        "platform_console.tests.test_feature_catalog.PlatformRequestMarkerMiddleware",
    ],
)
class PlatformFeatureCatalogTests(TestCase):
    def setUp(self):
        activate_public()
        FeatureGroupDefinition.objects.filter(
            key__in=CANONICAL_FEATURE_GROUPS
        ).delete()
        owner = get_user_model().objects.create_user(
            username="feature-owner",
            password="a-strong-test-password",
        )
        owner.groups.add(Group.objects.create(name="platform_owner"))
        self.client.force_login(owner)

    def test_catalog_page_lists_six_canonical_groups(self):
        response = self.client.get(
            "/features/",
            HTTP_HOST="platform.example.test",
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "6 features are not on the system")
        self.assertFalse(
            FeatureGroupDefinition.objects.filter(
                key__in=CANONICAL_FEATURE_GROUPS
            ).exists()
        )
        for _key, name, _description, _order in CANONICAL_FEATURE_CATALOG:
            self.assertContains(response, escape(name))
        self.assertContains(response, "Add missing features")

    def test_sync_creates_missing_definitions_and_audits_creation(self):
        response = self.client.post(
            "/features/sync/",
            HTTP_HOST="platform.example.test",
        )

        self.assertRedirects(
            response,
            "/features/",
            fetch_redirect_response=False,
        )
        self.assertEqual(
            set(
                FeatureGroupDefinition.objects.filter(
                    key__in=CANONICAL_FEATURE_GROUPS
                ).values_list("key", flat=True)
            ),
            set(CANONICAL_FEATURE_GROUPS),
        )
        event = PlatformAuditLog.objects.get(action="feature_catalog_sync")
        self.assertEqual(event.operator, "feature-owner")
        self.assertEqual(
            set(event.metadata["created_feature_groups"]),
            set(CANONICAL_FEATURE_GROUPS),
        )

    def test_sync_is_idempotent_and_preserves_existing_definitions(self):
        existing = FeatureGroupDefinition.objects.create(
            key="student_identity",
            name="Existing custom label",
            description="Keep this description.",
            display_order=9,
        )

        self.client.post(
            "/features/sync/",
            HTTP_HOST="platform.example.test",
        )
        self.client.post(
            "/features/sync/",
            HTTP_HOST="platform.example.test",
        )

        existing.refresh_from_db()
        self.assertEqual(existing.name, "Existing custom label")
        self.assertEqual(existing.description, "Keep this description.")
        self.assertEqual(existing.display_order, 9)
        self.assertEqual(
            FeatureGroupDefinition.objects.filter(
                key="student_identity"
            ).count(),
            1,
        )
        self.assertEqual(
            PlatformAuditLog.objects.filter(action="feature_catalog_sync").count(),
            1,
        )

    def test_non_owner_cannot_sync_catalog(self):
        operator = get_user_model().objects.create_user(
            username="feature-billing",
            password="a-strong-test-password",
        )
        operator.groups.add(Group.objects.create(name="platform_billing"))
        self.client.force_login(operator)

        response = self.client.post(
            "/features/sync/",
            HTTP_HOST="platform.example.test",
        )

        self.assertEqual(response.status_code, 403)
        self.assertFalse(
            FeatureGroupDefinition.objects.filter(
                key__in=CANONICAL_FEATURE_GROUPS
            ).exists()
        )
