from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.shortcuts import redirect
from django.urls import reverse

from core.permissions import get_available_workspaces, get_workspaces_for_route

# Apps whose pages belong to a school and follow its workspaces and subscription.
SCHOOL_NAMESPACES = frozenset({"core", "finance", "pta"})

READ_ONLY_EXEMPT_CORE_ROUTES = frozenset(
    {
        "login",
        "logout",
        "switch_workspace",
        "password_change",
        "password_reset",
        "whatsapp_webhook",
        "sms_inbound_webhook",
    }
)


class ActiveWorkspaceMiddleware:
    """Require the selected workspace for routes owned by that workspace."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        user = getattr(request, "user", None)
        if not user or not user.is_authenticated:
            return None

        resolver_match = getattr(request, "resolver_match", None)
        if not resolver_match or SCHOOL_NAMESPACES.isdisjoint(
            resolver_match.namespaces
        ):
            return None
        route_name = getattr(resolver_match, "url_name", None)

        # Enforce soft read-only mode on mutating tenant web requests while
        # keeping auth, workspace switch, and inbound webhooks working.
        if (
            request.method in {"POST", "PUT", "PATCH", "DELETE"}
            and route_name not in READ_ONLY_EXEMPT_CORE_ROUTES
        ):
            from tenancy.entitlements import is_subscription_read_only

            if is_subscription_read_only():
                msg = (
                    "This school's subscription is currently read-only. "
                    "Renew the subscription to restore write access."
                )
                messages.error(request, msg)
                if (
                    request.headers.get("HX-Request") == "true"
                    and request.headers.get("HX-Boosted") != "true"
                ):
                    return HttpResponse(
                        msg,
                        status=403,
                        headers={"HX-Redirect": reverse("core:tenant_billing")},
                    )
                raise PermissionDenied(msg)

        if user.is_superuser:
            return None
        required_workspaces = get_workspaces_for_route(route_name)
        if not required_workspaces:
            return None

        workspaces = get_available_workspaces(user)
        workspace_by_key = {workspace["key"]: workspace for workspace in workspaces}
        applicable_workspaces = set(required_workspaces).intersection(workspace_by_key)
        if not applicable_workspaces:
            return None

        active_workspace = request.session.get("active_workspace")
        if active_workspace == "teacher":
            active_workspace = "teaching"
        if active_workspace not in workspace_by_key:
            active_workspace = workspaces[0]["key"] if workspaces else None
        if active_workspace in applicable_workspaces:
            return None

        required_labels = [
            workspace_by_key[key]["label"]
            for key in required_workspaces
            if key in applicable_workspaces
        ]
        required_label = " or ".join(required_labels)
        messages.error(
            request,
            f"Switch to the {required_label} workspace before opening this page.",
        )
        dashboard_url = reverse("core:dashboard")
        if (
            request.headers.get("HX-Request") == "true"
            and request.headers.get("HX-Boosted") != "true"
        ):
            return HttpResponse(status=204, headers={"HX-Redirect": dashboard_url})
        return redirect(dashboard_url)
