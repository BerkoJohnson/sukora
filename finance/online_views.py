"""Staff list of online fee payments, and Paystack's notices (D53)."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from core.permissions import (
    FINANCE_ROLES,
    filter_queryset_by_student_campus,
    role_required,
)
from core.views import paginate_queryset

from . import online
from .models import OnlinePayment

# Far larger than any charge notice Paystack sends.
MAX_NOTICE_BYTES = 100_000


def _payments(user):
    return filter_queryset_by_student_campus(
        user,
        OnlinePayment.objects.select_related("student", "payment"),
        "student",
    )


@login_required
@role_required(*FINANCE_ROLES)
@require_GET
@never_cache
def online_payments_view(request):
    page, pagination_query = paginate_queryset(
        _payments(request.user).order_by("-created_at"), request, per_page=30
    )
    return render(
        request,
        "finance/online.html",
        {
            "payments_page": page,
            "pagination_query": pagination_query,
            "is_configured": online.is_configured(),
            "is_test": online.is_test_key(),
            "setting_name": online.env_name(),
            "webhook_url": request.build_absolute_uri(
                reverse("core:paystack_webhook")
            ),
        },
    )


@login_required
@role_required(*FINANCE_ROLES)
@require_POST
def online_payment_check_view(request, payment_pk):
    payment = get_object_or_404(_payments(request.user), pk=payment_pk)
    try:
        payment = online.confirm(payment)
    except online.ProviderUnavailable:
        messages.error(request, "Paystack could not be reached. Try again shortly.")
    else:
        messages.success(
            request, f"Paystack says: {payment.get_status_display().lower()}."
        )
    return redirect("finance:fees_online")


@csrf_exempt
@require_POST
def paystack_webhook_view(request):
    # Paystack cannot send a CSRF token; the signature proves who is calling.
    if int(request.META.get("CONTENT_LENGTH") or 0) > MAX_NOTICE_BYTES:
        return HttpResponse(status=413)
    status = online.handle_notice(
        request.body, request.headers.get("X-Paystack-Signature", "")
    )
    return HttpResponse(status=status)
