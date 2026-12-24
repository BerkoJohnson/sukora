import hashlib
import re

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.management import CommandError
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from platform_console.decorators import (
    OWNERS_ONLY,
    is_platform_owner,
    platform_owner_write_required,
    platform_required,
    refuse_platform_request,
)
from core.models import SECONDARY_SCHOOL_LEVELS
from platform_console.forms.onboarding import (
    ONBOARDING_STRUCTURE_FORMSETS,
    SHS_PROGRAMME_PRESETS,
    OnboardingAdminForm,
    OnboardingCalendarForm,
    OnboardingDomainForm,
    OnboardingFeaturesForm,
    OnboardingIdentityForm,
    OnboardingLevelsForm,
    OnboardingPlanForm,
    OnboardingReadinessForm,
    OnboardingRosterForm,
    OnboardingStructureForm,
    build_onboarding_structure_formsets,
    structure_sections,
)
from platform_console.views.activity import show_first_error
from tenancy.models import OnboardingSession, OnboardingStatus, PlatformJobStatus
from tenancy.services.enquiries import enquiry_setup, link_enquiry_to_setup
from tenancy.services.jobs import (
    PROVISIONING_STEP,
    can_queue_provisioning,
    job_is_stalled,
    queue_onboarding_provision,
)
from tenancy.services.onboarding import (
    SetupProfile,
    apply_onboarding_step,
    missing_setup_fields,
    onboarding_profile,
    process_onboarding_roster,
    save_onboarding_step,
)
from tenancy.services.school_setup import (
    count_basic_classes,
    describe_school_setup,
    summarize_tenant_roster,
)
from website.models import DemoRequest


_ROSTER_ROW_ERROR = re.compile(
    r"^(?P<sheet>.+?), row \d+: (?P<message>.+)$"
)
_ROSTER_ERROR_PREVIEW_LIMIT = 5


_FIELD_NAMES = {
    "school_name": "school name",
    "schema_name": "school ID",
    "domain": "domain",
    "enabled_levels": "school levels",
}

# Steps up to here describe the school before it is created.
_LAST_DRAFT_STEP = 4


def _school_is_created(session):
    return bool(session.tenant_id) and session.completed_step >= PROVISIONING_STEP


def _step_is_locked(session, step):
    """Answers used to create a school cannot change once that has started.

    The levels in step 1 are the exception: a mistake can still be corrected
    until setup is complete.
    """
    if step > _LAST_DRAFT_STEP or can_queue_provisioning(session):
        return False
    return not (step == 1 and _school_is_created(session))


def _job_progress_context(session):
    """Describe the provisioning job and whether it may be queued (again)."""
    job = session.job
    in_progress = job is not None and job.status in {
        PlatformJobStatus.QUEUED,
        PlatformJobStatus.RUNNING,
    }
    stalled = job_is_stalled(job)
    return {
        "session": session,
        "job": job,
        "job_in_progress": in_progress and not stalled,
        "job_stalled": stalled,
        "can_queue_job": can_queue_provisioning(session),
    }


def _summarize_roster_errors(errors):
    grouped_errors = {}
    for error in errors:
        match = _ROSTER_ROW_ERROR.match(error)
        key = (
            (match.group("sheet"), match.group("message"))
            if match
            else (None, error)
        )
        if key not in grouped_errors:
            grouped_errors[key] = {"message": error, "count": 0}
        grouped_errors[key]["count"] += 1

    return {
        "error_examples": list(grouped_errors.values())[
            :_ROSTER_ERROR_PREVIEW_LIMIT
        ],
        "distinct_error_count": len(grouped_errors),
        "error_count": len(errors),
    }


FINISHED_PREVIEW = 10
PIPELINE_COLUMNS = (
    (OnboardingStatus.DRAFT, "Filling in details"),
    (OnboardingStatus.READY, "Ready to create"),
    (OnboardingStatus.PROVISIONING, "Being created"),
    (OnboardingStatus.IN_PROGRESS, "Created, still being set up"),
)


def _describe_setups(sessions):
    sessions = list(sessions)
    for session in sessions:
        levels = (session.step_data or {}).get("enabled_levels") or ()
        session.level_labels = SetupProfile(tuple(levels)).labels
    return sessions


@platform_required
def onboarding_pipeline(request):
    unfinished = _describe_setups(
        OnboardingSession.objects.exclude(status=OnboardingStatus.COMPLETED)
    )
    finished = OnboardingSession.objects.filter(
        status=OnboardingStatus.COMPLETED
    ).select_related("tenant")
    finished_total = finished.count()
    show_all = request.GET.get("finished") == "all"
    # A failed setup job marks its session cancelled.
    failed = [
        session
        for session in unfinished
        if session.status == OnboardingStatus.CANCELLED
    ]
    columns = [
        {
            "label": label,
            "sessions": [session for session in unfinished if session.status == status],
        }
        for status, label in PIPELINE_COLUMNS
    ]
    if failed:
        columns.insert(
            0, {"label": "Setup failed – open to try again", "sessions": failed}
        )
    return render(
        request,
        "platform_console/onboarding/pipeline.html",
        {
            "columns": columns,
            "finished_sessions": _describe_setups(
                finished if show_all else finished[:FINISHED_PREVIEW]
            ),
            "finished_total": finished_total,
            "more_finished": not show_all and finished_total > FINISHED_PREVIEW,
            "platform_page_heading": "School setup",
            "show_console_shell": True,
        },
    )


@platform_owner_write_required
def onboarding_wizard(request, session_id=None):
    if session_id:
        session = get_object_or_404(OnboardingSession, pk=session_id)
    else:
        if not is_platform_owner(request.user):
            return refuse_platform_request(request, OWNERS_ONLY)
        # Saved with the first step, so opening the page leaves no empty draft.
        session = OnboardingSession(operator=request.user.get_username())
        lead_id = request.GET.get("lead") or ""
        if lead_id.isdecimal():
            session.lead = get_object_or_404(DemoRequest, pk=lead_id)
            existing = enquiry_setup(session.lead)
            if existing is not None:
                messages.info(
                    request, "A school setup was already started for this enquiry."
                )
                return redirect(
                    "platform_console:onboarding_wizard", session_id=existing.pk
                )
    if session.status == OnboardingStatus.COMPLETED:
        messages.info(request, "This school setup is already complete.")
        return redirect("platform_console:onboarding_pipeline")

    try:
        requested_step = int(request.GET.get("step", session.current_step))
    except (TypeError, ValueError):
        requested_step = session.current_step
    step = min(10, max(1, min(requested_step, session.current_step)))
    profile = onboarding_profile(session)
    sections = structure_sections(profile)
    class_levels = [
        level for level in profile.levels if level in SECONDARY_SCHOOL_LEVELS
    ]
    initial = dict(session.step_data) if step <= 4 or step == 7 else {}
    if session.pk is None and session.lead is not None:
        # The enquiry form allows longer names than a school may have.
        initial["school_name"] = session.lead.school_name[:150]
    if step == 1 and _school_is_created(session):
        initial.update(
            enabled_levels=profile.levels, residency_mode=profile.residency_mode
        )
    step_form = _step_form(session, step, profile, initial=initial)
    structure_choices = (
        _onboarding_structure_choices(
            session,
            initial=(session.step_data or {}).get("structure", {}),
        )
        if step == 8
        else _empty_structure_choices()
    )
    structure_formsets = build_onboarding_structure_formsets(
        initial=(session.step_data or {}).get("structure", {}),
        house_choices=structure_choices["house_choices"],
        dormitory_choices=structure_choices["dormitory_choices"],
        programme_choices=structure_choices["programme_choices"],
        class_programme_choices=structure_choices["class_programme_choices"],
        class_levels=class_levels,
        sections=sections,
    )
    roster_preview = None

    if request.method == "POST":
        try:
            submitted_step = int(request.POST.get("step", step))
        except (TypeError, ValueError):
            submitted_step = step
        if submitted_step > session.current_step:
            messages.error(
                request,
                "Complete the current step before moving ahead.",
            )
            if session.pk is None:
                return redirect("platform_console:onboarding_new")
            return redirect(
                "platform_console:onboarding_wizard",
                session_id=session.pk,
            )
        step = max(1, min(10, submitted_step))
        if _step_is_locked(session, step):
            messages.error(
                request,
                "The school's setup has started, so this step can no longer be "
                "changed here.",
            )
            return redirect(
                "platform_console:onboarding_wizard",
                session_id=session.pk,
            )
        step_form = _step_form(session, step, profile, request.POST, request.FILES)

        if step == 8:
            structure_choices = _onboarding_structure_choices(
                session,
                data=request.POST,
                initial=(session.step_data or {}).get("structure", {}),
            )
            structure_formsets = build_onboarding_structure_formsets(
                data=request.POST,
                initial=(session.step_data or {}).get("structure", {}),
                house_choices=structure_choices["house_choices"],
                dormitory_choices=structure_choices["dormitory_choices"],
                programme_choices=structure_choices["programme_choices"],
                class_programme_choices=structure_choices[
                    "class_programme_choices"
                ],
                class_levels=class_levels,
                sections=sections,
            )
            form_valid = step_form.is_valid()
            formsets_valid = [
                formset.is_valid()
                for formset in structure_formsets.values()
            ]
            if form_valid and all(formsets_valid):
                structure = {key: [] for key in ONBOARDING_STRUCTURE_FORMSETS}
                if profile.has_basic:
                    structure["basic_classes"] = step_form.class_counts()
                for key in sections:
                    selected_field = f"create_{key}"
                    entries = [
                        {
                            field: value
                            for field, value in entry.items()
                            if field != "DELETE"
                        }
                        for entry in structure_formsets[key].cleaned_data
                        if entry
                        and not entry.get("DELETE")
                        and any(
                            value not in (None, "", False)
                            for field, value in entry.items()
                            if field != "DELETE"
                        )
                    ]
                    if step_form.cleaned_data.get(selected_field) and not entries:
                        step_form.add_error(
                            selected_field,
                            "Enter at least one record for this structure type.",
                        )
                    elif entries and not step_form.cleaned_data.get(selected_field):
                        step_form.add_error(
                            selected_field,
                            "Select this structure type to create its records.",
                        )
                    structure[key] = entries

                if not step_form.errors:
                    values = dict(step_form.cleaned_data)
                    values["structure"] = structure
                    if _save_step(request, session, step, values):
                        return redirect(
                            "platform_console:onboarding_wizard",
                            session_id=session.pk,
                        )
        elif step == 9:
            if step_form.is_valid():
                values = dict(step_form.cleaned_data)
                uploaded_file = values.pop("roster_file", None)
                intent = request.POST.get("intent")
                if values.get("skip_roster") and uploaded_file is None:
                    if _save_step(request, session, step, values):
                        return redirect(
                            "platform_console:onboarding_wizard",
                            session_id=session.pk,
                        )
                elif uploaded_file is None:
                    step_form.add_error(
                        "roster_file",
                        (
                            "Choose the same file again to confirm the import."
                            if intent == "import"
                            else "Choose a file, or tick the box to skip this step."
                        ),
                    )
                elif intent not in {"preview", "import"}:
                    intent = "preview"

                if uploaded_file is not None and intent in {"preview", "import"}:
                    try:
                        uploaded_file_digest = _uploaded_file_digest(uploaded_file)
                        preview_digest = session.step_data.get(
                            "roster_preview_sha256"
                        )
                        confirm_import = (
                            intent == "import"
                            and preview_digest == uploaded_file_digest
                        )
                        with transaction.atomic():
                            validation, imported_count, import_errors = (
                                process_onboarding_roster(
                                    session,
                                    uploaded_file,
                                    commit=confirm_import,
                                )
                            )
                            roster_preview = {
                                "is_valid": validation.is_valid and not import_errors,
                                "row_count": validation.row_count,
                                "summary": summarize_tenant_roster(validation),
                                "sample_rows": validation.sample_rows,
                                "errors": import_errors,
                                **_summarize_roster_errors(import_errors),
                            }
                            if confirm_import:
                                if import_errors or imported_count == 0:
                                    for error in import_errors or [
                                        "No student records were imported."
                                    ]:
                                        messages.error(request, error)
                                else:
                                    values["roster_file_name"] = uploaded_file.name
                                    values["roster_imported_count"] = imported_count
                                    if _save_step(request, session, step, values):
                                        messages.success(
                                            request,
                                            f"Imported {imported_count} "
                                            f"student{'' if imported_count == 1 else 's'}.",
                                        )
                                        return redirect(
                                            "platform_console:onboarding_wizard",
                                            session_id=session.pk,
                                        )
                            else:
                                if (
                                    intent == "import"
                                    and preview_digest != uploaded_file_digest
                                ):
                                    messages.error(
                                        request,
                                        "Check this file first, then confirm the import.",
                                    )
                                preview_values = {
                                    "roster_preview_sha256": (
                                        uploaded_file_digest
                                        if validation.is_valid and not import_errors
                                        else ""
                                    )
                                }
                                save_onboarding_step(
                                    session,
                                    step=step,
                                    values=preview_values,
                                    complete_step=False,
                                )
                    except (ValidationError, CommandError) as error:
                        _show_step_error(request, step_form, error)
        elif step_form and step_form.is_valid():
            values = dict(step_form.cleaned_data)
            starts_from_enquiry = session.pk is None and session.lead is not None
            if session.pk is None:
                session.save()
            if _save_step(request, session, step, values):
                if starts_from_enquiry:
                    link_enquiry_to_setup(
                        session, operator=request.user.get_username()
                    )
                return redirect(
                    "platform_console:onboarding_wizard",
                    session_id=session.pk,
                )

        if step_form is not None and step_form.errors:
            show_first_error(step_form)

    context = {
        **_job_progress_context(session),
        "step": step,
        "step_form": step_form,
        "profile": profile,
        "school_is_created": _school_is_created(session),
        "step_is_locked": _step_is_locked(session, step),
        "class_level": class_levels[0] if len(class_levels) == 1 else "",
        "setup_summary": _setup_summary(session) if step == 10 else None,
        "structure_formsets": structure_formsets,
        "structure_groups": (
            _structure_groups(
                step_form,
                structure_formsets,
                structure_choices,
            )
            if step == 8
            else []
        ),
        "structure_options": {
            "houses": structure_choices["house_names"],
            "dormitories": [
                {
                    "house": house_name,
                    "name": name,
                    "gender": gender,
                }
                for house_name, name, gender in structure_choices["dormitories"]
            ],
            "programmes": [
                {"name": name, "code": code}
                for name, code in structure_choices["programmes"]
                if name and code
            ],
        },
        "persisted_house_names": [
            name.lower() for name in structure_choices["persisted_house_names"]
        ],
        "roster_preview": roster_preview,
        "quote_preview": (
            __import__("tenancy.services.onboarding", fromlist=["preview_onboarding_quote"]).preview_onboarding_quote(
                {
                    **(session.step_data or {}),
                    **(step_form.cleaned_data if getattr(step_form, "is_bound", False) and step_form.is_valid() else {}),
                }
            )
            if step == 4
            else None
        ),
        "can_edit_setup": is_platform_owner(request.user),
        "platform_page_heading": (session.step_data or {}).get("school_name")
        or "New school",
        "show_console_shell": True,
    }
    return render(
        request,
        "platform_console/onboarding/wizard.html",
        context,
    )


def _setup_summary(session):
    if not _school_is_created(session):
        return None
    with session.tenant:
        return describe_school_setup()


def _structure_groups(step_form, formsets, choices):
    definitions = (
        ("houses", "Houses", "House", "create_houses", None),
        ("dormitories", "Dormitories", "Dormitory", "create_dormitories", "houses"),
        ("rooms", "Rooms", "Room", "create_rooms", "dormitories"),
        ("programmes", "Programmes", "Programme", "create_programmes", None),
        (
            "class_groups",
            "Class groups",
            "Class group",
            "create_class_groups",
            "programmes",
        ),
    )
    if step_form is None:
        return []
    return [
        {
            "key": key,
            "label": label,
            "singular": singular,
            "formset": formsets[key],
            "flag": step_form[flag_name],
            "depends_on": parent_key,
            "has_parent": (
                True
                if parent_key is None
                else bool(choices[f"{parent_key}_available"])
            ),
        }
        for key, label, singular, flag_name, parent_key in definitions
        if key in formsets
    ]


def _onboarding_structure_choices(session, *, data=None, initial=None):
    initial = initial or {}
    existing_houses = []
    existing_dormitories = []
    existing_programmes = []
    if session.tenant_id:
        from core.models import Dormitory, House, Programme

        with session.tenant:
            existing_houses = list(
                House.objects.order_by("name").values_list("name", flat=True)
            )
            existing_dormitories = list(
                Dormitory.objects.select_related("house")
                .order_by("house__name", "name")
                .values_list("house__name", "name", "gender")
            )
            existing_programmes = list(
                Programme.objects.order_by("name").values_list("name", "code")
            )

    house_names = list(existing_houses)
    dormitories = list(existing_dormitories)
    programmes = list(existing_programmes)
    for row in initial.get("houses", []):
        house_names.append(row.get("name", ""))
    for row in initial.get("dormitories", []):
        dormitories.append(
            (row.get("house_name", ""), row.get("name", ""), row.get("gender", ""))
        )
    for row in initial.get("programmes", []):
        programmes.append((row.get("name", ""), row.get("code", "")))

    for row in _posted_structure_rows(data, "houses", ("name",)):
        house_names.append(row["name"])
    for row in _posted_structure_rows(
        data,
        "dormitories",
        ("house_name", "name", "gender"),
    ):
        dormitories.append(
            (row["house_name"], row["name"], row["gender"])
        )
    for row in _posted_structure_rows(data, "programmes", ("name", "code")):
        programmes.append((row["name"], row["code"]))

    house_names = _unique_text_values(house_names)
    dormitories = _unique_dormitory_values(dormitories)
    programme_names = _unique_text_values(
        [*SHS_PROGRAMME_PRESETS, *(name for name, _ in programmes)]
    )
    coded_programme_names = _unique_text_values(
        name for name, code in programmes if name and code
    )
    return {
        "house_choices": [(name, name) for name in house_names],
        "dormitory_choices": [
            (name, name)
            for name in _unique_text_values(row[1] for row in dormitories)
        ],
        "programme_choices": [(name, name) for name in programme_names],
        "class_programme_choices": [
            (name, name) for name in coded_programme_names
        ],
        "house_names": house_names,
        "dormitories": dormitories,
        "programmes": programmes,
        "persisted_house_names": existing_houses,
        "houses_available": bool(house_names),
        "dormitories_available": bool(dormitories),
        "programmes_available": bool(coded_programme_names),
    }


def _empty_structure_choices():
    return {
        "house_choices": [],
        "dormitory_choices": [],
        "programme_choices": [(name, name) for name in SHS_PROGRAMME_PRESETS],
        "class_programme_choices": [],
        "house_names": [],
        "dormitories": [],
        "programmes": [],
        "persisted_house_names": [],
        "houses_available": False,
        "dormitories_available": False,
        "programmes_available": False,
    }


def _posted_structure_rows(data, prefix, fields):
    if data is None:
        return []
    try:
        total = min(20, max(0, int(data.get(f"{prefix}-TOTAL_FORMS", 0))))
    except (TypeError, ValueError):
        total = 0
    rows = []
    for index in range(total):
        if str(data.get(f"{prefix}-{index}-DELETE", "")).lower() in {
            "on",
            "true",
            "1",
        }:
            continue
        values = {
            field: str(data.get(f"{prefix}-{index}-{field}", "")).strip()
            for field in fields
        }
        if values.get("DELETE") == "on":
            continue
        rows.append(values)
    return rows


def _unique_text_values(values):
    found = {}
    for value in values:
        text = str(value or "").strip()
        if text:
            found.setdefault(text.casefold(), text)
    return sorted(found.values(), key=str.casefold)


def _unique_dormitory_values(values):
    found = {}
    for house_name, name, gender in values:
        house_name = str(house_name or "").strip()
        name = str(name or "").strip()
        gender = str(gender or "").strip()
        if house_name and name and gender:
            found.setdefault(
                (house_name.casefold(), name.casefold(), gender),
                (house_name, name, gender),
            )
    return list(found.values())


def _step_form(session, step, profile, *args, **kwargs):
    created = _school_is_created(session)
    forms = {
        1: OnboardingLevelsForm if created else OnboardingIdentityForm,
        2: OnboardingDomainForm,
        3: OnboardingPlanForm,
        4: OnboardingFeaturesForm,
        6: OnboardingAdminForm,
        7: OnboardingCalendarForm,
        8: OnboardingStructureForm,
        9: OnboardingRosterForm,
        10: OnboardingReadinessForm,
    }
    form_class = forms.get(step)
    if form_class is None:
        return None
    if step == 4:
        kwargs["plan_tier"] = session.step_data.get("plan_tier", "free")
        kwargs["billing_cycle"] = session.step_data.get("billing_cycle", "termly")
    if step in {4, 7, 8}:
        kwargs["profile"] = profile
    if step == 8 and created and profile.has_basic:
        with session.tenant:
            kwargs["class_counts"] = count_basic_classes()
    return form_class(*args, **kwargs)


def _save_step(request, session, step, values):
    try:
        with transaction.atomic():
            if step in {6, 7, 8, 10} or (step == 1 and _school_is_created(session)):
                apply_onboarding_step(
                    session,
                    step=step,
                    values=values,
                    operator=request.user.get_username(),
                )
            save_onboarding_step(
                session,
                step=step,
                values=_json_safe_values(values),
            )
            session.current_step = max(
                session.current_step,
                min(10, step + 1),
            )
            if step == 4:
                if session.status == OnboardingStatus.DRAFT:
                    session.status = OnboardingStatus.READY
            elif 6 <= step <= 9:
                session.status = OnboardingStatus.IN_PROGRESS
            elif step == 10:
                session.status = OnboardingStatus.COMPLETED
            session.save(update_fields=["current_step", "status", "updated_at"])
    except (ValidationError, CommandError) as error:
        _show_step_error(request, None, error)
        return False
    messages.success(
        request,
        (
            "Setup complete. Once the school is active, send the "
            "administrator a sign-in link from the school's page."
        )
        if step == 10
        else f"Step {step} saved.",
    )
    return True


def _json_safe_values(values):
    from decimal import Decimal

    result = {}
    for key, value in values.items():
        if hasattr(value, "isoformat") and callable(value.isoformat):
            result[key] = value.isoformat()
        elif isinstance(value, Decimal):
            result[key] = str(value)
        else:
            result[key] = value
    return result


def _uploaded_file_digest(uploaded_file):
    digest = hashlib.sha256()
    digest.update(str(uploaded_file.name).encode("utf-8"))
    digest.update(b"\0")
    digest.update(
        str(getattr(uploaded_file, "content_type", "") or "").encode("utf-8")
    )
    digest.update(b"\0")
    uploaded_file.seek(0)
    for chunk in uploaded_file.chunks():
        digest.update(chunk)
    uploaded_file.seek(0)
    return digest.hexdigest()


def _show_step_error(request, form, error):
    errors = error.messages if isinstance(error, ValidationError) else [str(error)]
    for message in errors:
        if form is not None:
            form.add_error(None, message)
        else:
            messages.error(request, message)


@require_POST
@platform_owner_write_required
def onboarding_start_provision(request, session_id):
    session = get_object_or_404(OnboardingSession, pk=session_id)
    if session.completed_step < 4:
        messages.error(
            request,
            "Complete steps 1 to 4 before creating the school.",
        )
        return redirect(
            "platform_console:onboarding_wizard",
            session_id=session.pk,
        )
    if session.completed_step >= PROVISIONING_STEP:
        messages.info(request, "This school has already been set up.")
        return redirect("platform_console:onboarding_wizard", session_id=session.pk)
    missing = missing_setup_fields(session)
    if missing:
        messages.error(
            request,
            "Choose the school's levels before creating it."
            if missing == ["enabled_levels"]
            else "Some details are missing: "
            + ", ".join(_FIELD_NAMES.get(name, name) for name in missing),
        )
        return redirect(
            reverse("platform_console:onboarding_wizard", args=[session.pk]) + "?step=1"
        )
    try:
        queue_onboarding_provision(session, operator=request.user.get_username())
        messages.success(request, "The school is being created. This can take a few minutes.")
    except ValueError as error:
        messages.info(request, str(error))
    return redirect("platform_console:onboarding_wizard", session_id=session.pk)


@platform_required
def onboarding_job_progress(request, session_id):
    session = get_object_or_404(OnboardingSession, pk=session_id)
    return render(
        request,
        "platform_console/onboarding/partials/job_progress.html",
        _job_progress_context(session),
    )
