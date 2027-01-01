"""Keep PTA accounts inside the PTA portal."""

from django.http import HttpResponse
from django.shortcuts import redirect
from django.urls import reverse

from .access import is_pta_account

# Pages a PTA account may open outside the portal: signing in and out, choosing a
# password, and links sent to the same person as a parent.
OPEN_ROUTES = frozenset(
    {
        "login",
        "logout",
        "password_reset_confirm",
        "pwa_manifest",
        "pwa_service_worker",
        "healthz",
        "guardian_exeat_decision",
        "public_student_exeat",
    }
)


class PtaAccountMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        match = getattr(request, "resolver_match", None)
        if match is None or "pta" in match.namespaces or match.url_name in OPEN_ROUTES:
            return None
        if not is_pta_account(getattr(request, "user", None)):
            return None
        home = reverse("pta:pta_home")
        if request.headers.get("HX-Request") == "true":
            return HttpResponse(status=204, headers={"HX-Redirect": home})
        return redirect(home)
