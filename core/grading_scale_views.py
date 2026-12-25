"""The school's own grades for KG, Primary and SHS/SHTS (D20, D34)."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.forms import formset_factory
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from core.forms import BaseGradeRows, GradeRowForm
from core.models import AuditEvent, GradeBand, GradingScale, SchoolConfiguration
from core.permissions import ADMIN_ROLES, role_required
from core.services.teaching_learning import STANDARD_SHS_BANDS
from tenancy.entitlements import tenant_feature_required

Level = GradingScale.Level
MOST_GRADES = 20
GradeRows = formset_factory(
    GradeRowForm,
    formset=BaseGradeRows,
    extra=3,
    max_num=MOST_GRADES,
    validate_max=True,
)


def _school_levels():
    """The levels this school teaches that may have their own grades."""
    school = SchoolConfiguration.for_levels()
    taught = set(school.enabled_levels)
    if school.has_secondary_levels:
        # SHTS shares the SHS scale.
        taught.add(Level.SHS.value)
    return [level for level in Level if level.value in taught]


def _saved_bands(level):
    return list(
        GradeBand.objects.filter(scale__school_level=level)
        .order_by("-minimum_score")
        .values_list("grade", "remark", "minimum_score")
    )


def _is_own(level, bands):
    # Every school starts with the standard SHS grades already saved.
    return bool(bands) and not (
        level == Level.SHS and bands == list(STANDARD_SHS_BANDS)
    )


def _described(bands):
    return [
        {"grade": grade, "remark": remark, "from": f"{score.normalize():f}"}
        for grade, remark, score in bands
    ]


def _replace_bands(level, bands, actor):
    """Store ``bands`` as the whole scale, or go back to the usual grades if empty."""
    with transaction.atomic():
        scale, _ = GradingScale.objects.get_or_create(school_level=level)
        GradingScale.objects.select_for_update().get(pk=scale.pk)
        before = _saved_bands(level)
        # Replacing every row lets two grades swap names or scores.
        scale.bands.all().delete()
        if bands:
            GradeBand.objects.bulk_create(
                GradeBand(scale=scale, grade=grade, remark=remark, minimum_score=score)
                for grade, remark, score in bands
            )
            scale.save(update_fields=["updated_at"])
        else:
            scale.delete()
        done = "Changed" if bands else "Removed"
        AuditEvent.record(
            actor=actor,
            action=AuditEvent.Action.GRADING_SCALE,
            target_type="GradingScale",
            target_id=level.value,
            summary=f"{done} the {level.label} grades",
            before={"grades": _described(before)},
            after={"grades": _described(bands)},
        )


def _card(level, rows=None):
    saved = _saved_bands(level)
    shown = saved or (STANDARD_SHS_BANDS if level == Level.SHS else [])
    if rows is None:
        rows = GradeRows(
            initial=[
                {
                    "grade": grade,
                    "remark": remark,
                    "minimum_score": f"{score.normalize():f}",
                }
                for grade, remark, score in shown
            ],
            prefix=level.value,
        )
    return {"level": level, "rows": rows, "is_own": _is_own(level, saved)}


@login_required
@tenant_feature_required("academic_features")
@role_required(*ADMIN_ROLES)
@require_http_methods(["GET", "POST"])
@never_cache
def grading_scales_view(request):
    levels = _school_levels()
    sent, rows = None, None
    if request.method == "POST":
        sent = next(
            (level for level in levels if level.value == request.POST.get("level")), None
        )
        if sent is None:
            raise Http404("This school does not set grades for that level.")
        if request.POST.get("action") == "reset":
            if _is_own(sent, _saved_bands(sent)):
                _replace_bands(sent, [], request.user)
            messages.success(request, f"The {sent.label} grades were reset.")
            return redirect("core:grading_scales")
        rows = GradeRows(request.POST, prefix=sent.value)
        if rows.is_valid():
            bands = rows.bands()
            if bands == _saved_bands(sent):
                messages.info(request, "Nothing was changed.")
            else:
                _replace_bands(sent, bands, request.user)
                messages.success(request, f"The {sent.label} grades were saved.")
            return redirect("core:grading_scales")
    return render(
        request,
        "core/config/grading_scales.html",
        {
            "cards": [_card(level, rows if level == sent else None) for level in levels],
            "has_jhs": "JHS" in SchoolConfiguration.for_levels().enabled_levels,
        },
    )
