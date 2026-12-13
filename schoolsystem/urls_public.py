"""URLconf for the public Eden Creative Systems marketing website.

This URLconf is selected by ``tenancy.middleware.VerifiedDomainRoutingMiddleware``,
which sets ``request.urlconf`` to ``settings.PUBLIC_WEBSITE_URLCONF`` (this
module) for any host listed in ``settings.PUBLIC_WEBSITE_DOMAIN``, after
activating the public schema.

It is deliberately *not* declared as ``TENANTS["public"]["URLCONF"]``:
``django-pgschemas`` rejects a ``URLCONF`` key on the public schema (see
``django_pgschemas.checks.ensure_public_schema``), so the public host is
dispatched with a project setting instead.

Only the public website is routed. The authenticated school application
(``core``) and the Django admin are deliberately absent, so this URLconf
cannot expose school operations, student records, or tenant data.
"""
from django.urls import include, path

from core.api.views import meta as public_api
from core.api.views import telemetry
from core import views as core_views
from website import api as website_api
from website import views

urlpatterns = [
    path("api/v1/telemetry/client-error/", telemetry.report_client_error, name="public_report_client_error"),
    path("api/v1/public/schools/", public_api.public_schools, name="public_schools"),
    # VerifiedDomainRoutingMiddleware deliberately restricts /api/ on the
    # public host to the existing public endpoints, so platform routes use a
    # separate versioned prefix while retaining the shared API envelope.
    path(
        "platform-api/v1/",
        include("platform_console.api_urls"),
    ),
    path("api/v1/public/demo-requests/", website_api.demo_request, name="public_demo_request"),
    path("webhooks/whatsapp/", core_views.whatsapp_webhook_view, name="public_whatsapp_webhook"),
    path("robots.txt", views.robots_txt, name="public_robots_txt"),
    path("sitemap.xml", views.sitemap_xml, name="public_sitemap_xml"),
    path("", include("website.urls")),
]

handler403 = "website.views.public_permission_denied_view"
handler404 = "website.views.public_page_not_found_view"
handler500 = "website.views.public_server_error_view"
