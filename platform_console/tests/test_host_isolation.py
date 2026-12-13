from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied
from django.core.management import call_command
from django.http import Http404, HttpResponse
from django.test import RequestFactory, TestCase, override_settings
from django_pgschemas.routing.info import DomainInfo

from core.context_processors import header_context
from core.models import SchoolConfiguration
from platform_console.decorators import platform_required
from tenancy.middleware import VerifiedDomainRoutingMiddleware
from tenancy.models import PlatformAuditLog


class PlatformRequestMarkerMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.is_platform_console = True
        return self.get_response(request)


@override_settings(
    ALLOWED_HOSTS=["*"],
    PLATFORM_ADMIN_DOMAIN="platform.example.test",
    PUBLIC_WEBSITE_DOMAIN="marketing.example.test",
    PUBLIC_WEBSITE_ENABLED=True,
    PLATFORM_CONSOLE_URLCONF="schoolsystem.urls_platform",
    MIDDLEWARE=[
        "platform_console.tests.test_host_isolation.PlatformRequestMarkerMiddleware",
        *settings.MIDDLEWARE,
    ],
)
class PlatformHostIsolationTests(TestCase):
    def setUp(self):
        VerifiedDomainRoutingMiddleware._public_hosts_cache = None

    def tearDown(self):
        VerifiedDomainRoutingMiddleware._public_hosts_cache = None

    def test_platform_authentication_is_installed_in_public_schema(self):
        for app in (
            "django.contrib.auth",
            "django.contrib.sessions",
            "django.contrib.messages",
            "platform_console",
        ):
            with self.subTest(app=app):
                self.assertIn(app, settings.PUBLIC_APPS)
                self.assertIn(app, settings.TENANTS["public"]["APPS"])
        self.assertNotIn("platform_console", settings.TENANT_APPS)

    def test_platform_host_uses_console_and_keeps_operator_session_cookie(self):
        captured = {}

        def get_response(request):
            captured["urlconf"] = request.urlconf
            captured["is_platform_console"] = request.is_platform_console
            captured["cookies"] = dict(request.COOKIES)
            captured["has_tenant"] = hasattr(request, "tenant")
            return HttpResponse("ok")

        request = RequestFactory().get(
            "/",
            HTTP_HOST="platform.example.test",
        )
        request.COOKIES["sessionid"] = "operator-session"
        middleware = VerifiedDomainRoutingMiddleware(get_response)
        with mock.patch("tenancy.middleware.activate_public"), mock.patch(
            "tenancy.middleware.set_urlconf"
        ):
            response = middleware(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(captured["urlconf"], "schoolsystem.urls_platform")
        self.assertTrue(captured["is_platform_console"])
        self.assertNotIn("tenant", captured)
        self.assertEqual(captured["cookies"]["sessionid"], "operator-session")

    def test_platform_hostname_conflicting_with_tenant_domain_is_rejected(self):
        with mock.patch("tenancy.middleware.Domain") as domain_model:
            domain_model.objects.filter.return_value.exists.return_value = True
            middleware = VerifiedDomainRoutingMiddleware(
                mock.Mock(return_value=HttpResponse("should not run"))
            )
            request = RequestFactory().get(
                "/", HTTP_HOST="platform.example.test"
            )
            with mock.patch("tenancy.middleware.activate_public"):
                with self.assertRaises(Http404):
                    middleware(request)
            domain_model.objects.filter.assert_called_once_with(
                domain="platform.example.test"
            )

    def test_marketing_host_remains_separate_and_drops_session_cookie(self):
        captured = {}

        def get_response(request):
            captured["urlconf"] = request.urlconf
            captured["cookies"] = dict(request.COOKIES)
            return HttpResponse("ok")

        request = RequestFactory().get(
            "/",
            HTTP_HOST="marketing.example.test",
        )
        request.COOKIES["sessionid"] = "operator-session"
        middleware = VerifiedDomainRoutingMiddleware(get_response)
        with mock.patch("tenancy.middleware.activate_public"), mock.patch(
            "tenancy.middleware.set_urlconf"
        ):
            response = middleware(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(captured["urlconf"], "schoolsystem.urls_public")
        self.assertNotIn("sessionid", captured["cookies"])

    @mock.patch("tenancy.middleware.Domain")
    def test_tenant_host_cannot_reach_the_console(self, domain_model):
        domain_model.objects.select_related.return_value.filter.return_value.first.return_value = (
            None
        )
        get_response = mock.Mock(return_value=HttpResponse("should not run"))
        request = RequestFactory().get("/", HTTP_HOST="school.example.test")
        middleware = VerifiedDomainRoutingMiddleware(get_response)

        with mock.patch("tenancy.middleware.activate_public"):
            with self.assertRaises(Http404):
                middleware(request)
        get_response.assert_not_called()

    @mock.patch("tenancy.middleware.activate")
    @mock.patch("tenancy.middleware.Domain")
    def test_verified_tenant_host_keeps_the_school_urlconf(
        self, domain_model, activate
    ):
        tenant = mock.Mock(schema_name="school_schema")
        domain_model.objects.select_related.return_value.filter.return_value.first.return_value = (
            mock.Mock(tenant=tenant)
        )
        captured = {}

        def get_response(request):
            captured["urlconf"] = request.urlconf
            captured["tenant"] = request.tenant
            return HttpResponse("ok")

        request = RequestFactory().get("/", HTTP_HOST="school.example.test")
        middleware = VerifiedDomainRoutingMiddleware(get_response)
        with mock.patch("tenancy.middleware.activate_public"), mock.patch(
            "tenancy.middleware.set_urlconf"
        ):
            response = middleware(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(captured["urlconf"], "schoolsystem.urls")
        self.assertIs(captured["tenant"], tenant)
        self.assertIsInstance(tenant.routing, DomainInfo)

    @override_settings(ROOT_URLCONF="schoolsystem.urls_platform")
    def test_anonymous_dashboard_request_redirects_to_login(self):
        response = self.client.get("/", HTTP_HOST="platform.example.test")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/login/?next=/")

    @override_settings(ROOT_URLCONF="schoolsystem.urls_platform")
    def test_login_page_renders_on_the_platform_host(self):
        response = self.client.get(
            "/login/", HTTP_HOST="platform.example.test"
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Platform Console")
        self.assertContains(response, "authorized platform operator")

    @override_settings(ROOT_URLCONF="schoolsystem.urls_platform")
    def test_authenticated_non_operator_receives_forbidden(self):
        user = get_user_model().objects.create_user(
            username="school-user",
            password="not-a-platform-password",
        )
        self.client.force_login(user)

        response = self.client.get("/", HTTP_HOST="platform.example.test")

        self.assertEqual(response.status_code, 403)

    @override_settings(ROOT_URLCONF="schoolsystem.urls_platform")
    @mock.patch("platform_console.views.auth.is_rate_limited", return_value=False)
    def test_platform_operator_can_sign_in(self, _rate_limited):
        operator = get_user_model().objects.create_user(
            username="platform-login",
            password="strong-platform-password",
        )
        operator.groups.add(Group.objects.create(name="platform_support"))

        response = self.client.post(
            "/login/",
            {
                "username": "platform-login",
                "password": "strong-platform-password",
            },
            HTTP_HOST="platform.example.test",
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/")
        self.assertEqual(
            self.client.get("/", HTTP_HOST="platform.example.test").status_code,
            200,
        )

    @override_settings(ROOT_URLCONF="schoolsystem.urls_platform")
    @mock.patch("platform_console.views.auth.authenticate")
    @mock.patch("platform_console.views.auth.is_rate_limited", return_value=True)
    def test_platform_login_rate_limit_prevents_authentication(
        self, _rate_limited, authenticate
    ):
        response = self.client.post(
            "/login/",
            {"username": "operator", "password": "guess"},
            HTTP_HOST="platform.example.test",
        )

        self.assertEqual(response.status_code, 429)
        authenticate.assert_not_called()

    @mock.patch("core.models.UserProfile.objects.get_or_create")
    @mock.patch("core.models.get_current_schema")
    @mock.patch(
        "platform_console.management.commands.create_platform_operator.getpass.getpass",
        side_effect=["Vx#29Qm!7pL4Z", "Vx#29Qm!7pL4Z"],
    )
    def test_operator_command_assigns_role_and_writes_audit(
        self, _getpass, get_current_schema, get_or_create_profile
    ):
        get_current_schema.return_value.schema_name = "public"

        call_command(
            "create_platform_operator",
            "new-platform-operator",
            email="operator@example.test",
            role="platform_billing",
            stdout=mock.Mock(),
        )

        operator = get_user_model().objects.get(username="new-platform-operator")
        self.assertTrue(operator.is_staff)
        self.assertTrue(
            operator.groups.filter(name="platform_billing").exists()
        )
        self.assertTrue(
            PlatformAuditLog.objects.filter(
                action="platform_operator_create",
                operator="cli",
                metadata__username="new-platform-operator",
            ).exists()
        )
        get_or_create_profile.assert_not_called()


class PlatformDecoratorSafetyTests(TestCase):
    def test_platform_context_does_not_query_school_tables(self):
        request = RequestFactory().get("/")
        request.is_platform_console = True
        request.user = mock.Mock(is_authenticated=True)

        with mock.patch.object(
            SchoolConfiguration,
            "get_solo",
            side_effect=AssertionError(
                "Platform Console context must not query school tables."
            ),
        ):
            with self.assertNumQueries(0):
                context = header_context(request)

        self.assertEqual(context["user_role_display"], "Guest")

    def test_tenant_request_is_rejected_before_authorization(self):
        request = RequestFactory().get("/")
        request.user = mock.Mock(is_authenticated=True, is_superuser=True)
        request.tenant = mock.Mock()
        protected = platform_required(lambda _request: HttpResponse("ok"))

        with self.assertRaises(PermissionDenied):
            protected(request)
