"""
Operations and domain service layer for Roll Call muster sessions and attendance tracking.
Handles automated roster generation, active exeat reconciliation, and attendance status workflows.
"""

import hashlib
from datetime import date, time
from typing import Optional, List
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from core.models import (
    Student,
    House,
    Dormitory,
    DORMITORY_GENDER_BY_STUDENT_GENDER,
    HouseMaster,
    AcademicTerm,
    AuditEvent,
    OperationalSettings,
    ROLL_CALL_SESSION_TIMEOUT,
    RollCallSession,
    RollCallEntry,
    RollCallMarkIdempotency,
    RollCallCorrection,
    RollCallAbsenceFollowUp,
    Exeat,
    ExeatMovement,
    ExeatReconciliation,
    SickBayVisit,
    DisciplinaryRecord,
)

ROLL_CALL_TIME_WINDOWS = {
    RollCallSession.SessionType.MORNING: (
        time(4, 30),
        time(6, 30),
        "4:30 AM and 6:30 AM",
    ),
    RollCallSession.SessionType.EVENING: (
        time(17, 0),
        time(22, 0),
        "5:00 PM and 10:00 PM",
    ),
}


def validate_roll_call_start_time(session_type, now=None):
    """Reject scheduled roll calls outside their school-local start windows."""
    window = ROLL_CALL_TIME_WINDOWS.get(session_type)
    if window is None:
        return

    start, end, display_window = window
    local_time = timezone.localtime(now or timezone.now()).time()
    if not start <= local_time <= end:
        label = dict(RollCallSession.SessionType.choices)[session_type]
        raise ValidationError(
            f"{label} can only be started between {display_window} local time."
        )


def _require_roll_call_entitlement():
    from tenancy.entitlements import feature_enabled

    if not feature_enabled("roll_call"):
        raise ValueError("This tenant's subscription does not include roll call.")


def _reject_voided(session):
    """A voided muster is withdrawn from view but its rows stay (DECISIONS.md D1)."""
    if session.status == RollCallSession.Status.VOIDED:
        raise ValueError("This roll call session was voided and can no longer change.")


def _active_exeat_student_ids(student_ids):
    movement_student_ids = ExeatMovement.objects.filter(
        exeat__student_id__in=student_ids,
        actual_departure__isnull=False,
        actual_return__isnull=True,
    ).values_list("exeat__student_id", flat=True)
    reconciled_student_ids = ExeatReconciliation.objects.filter(
        exeat__student_id__in=student_ids,
        outcome=ExeatReconciliation.Outcome.STUDENT_OUT,
        actual_return__isnull=True,
    ).values_list("exeat__student_id", flat=True)
    return set(movement_student_ids).union(reconciled_student_ids)


def _active_sick_bay_student_ids(student_ids, at=None):
    at = at or timezone.now()
    return set(
        SickBayVisit.objects.filter(
            student_id__in=student_ids,
            checked_in_at__lte=at,
            checked_out_at__isnull=True,
        ).values_list("student_id", flat=True)
    )


def _ensure_not_blocked_from_present(student_id) -> None:
    """Reject marking a student Present while out on exeat or admitted to sick bay."""
    student_ids = [student_id]
    if _active_exeat_student_ids(student_ids):
        raise ValueError(
            "This student has an unreturned gate exeat and cannot be marked present."
        )
    if _active_sick_bay_student_ids(student_ids):
        raise ValueError(
            "This student has an open sick-bay visit and cannot be marked present."
        )


def _ensure_on_exeat_is_true(student_id) -> None:
    """Reject On Exeat unless the student is out, or holds a pass that covers now."""
    if _active_exeat_student_ids([student_id]):
        return
    now = timezone.now()
    has_pass = (
        Exeat.objects.filter(
            student_id=student_id,
            status=Exeat.Status.APPROVED,
            expected_departure__lte=now,
            expected_return__gte=now,
            movement__actual_return__isnull=True,
        )
        .exclude(
            reconciliation__outcome__in=(
                ExeatReconciliation.Outcome.UNUSED,
                ExeatReconciliation.Outcome.RETURNED,
            )
        )
        .exists()
    )
    if not has_pass:
        raise ValueError(
            "This student has no approved exeat for this time and cannot be "
            "marked On Exeat."
        )


def resolve_roll_call_conductor(user, house: House) -> Optional[HouseMaster]:
    """Return the actor's HouseMaster profile when scoped to this house or school-wide."""
    housemaster = getattr(user, "housemaster", None)
    if housemaster is None:
        return None
    if housemaster.house_id == house.pk or housemaster.is_senior_housemaster:
        return housemaster
    return None


def _format_local_timestamp(at) -> str:
    local_dt = timezone.localtime(at)
    tz_label = local_dt.tzname()
    formatted = local_dt.strftime("%Y-%m-%d %H:%M")
    return f"{formatted} {tz_label}" if tz_label else formatted


def _active_same_day_sessions_for_student(student: Student, event_at):
    """Return locked, unexpired IN_PROGRESS sessions matching a student on event_at's date."""
    event_date = timezone.localtime(event_at).date()
    sessions = list(
        RollCallSession.objects.select_for_update()
        .filter(
            house_id=student.house_id,
            date=event_date,
            status=RollCallSession.Status.IN_PROGRESS,
        )
        .filter(Q(dormitory__isnull=True) | Q(dormitory_id=student.dormitory_id))
    )
    return [session for session in sessions if not session.is_expired]


def create_roll_call_session(
    house: House,
    session_type: str = RollCallSession.SessionType.EVENING,
    inspection_date: Optional[date] = None,
    conducted_by: Optional[HouseMaster] = None,
    created_by=None,
    dormitory: Optional[Dormitory] = None,
    gender: Optional[str] = None,
    academic_term: Optional[AcademicTerm] = None,
    notes: Optional[str] = None,
) -> RollCallSession:
    """
    Creates a new RollCallSession and provisions entries for active boarders in
    the selected dormitory. The optional gender-only path remains for legacy
    internal callers; web and API creation always require one dormitory.

    Students start UNMARKED unless an active, unreturned gate exeat automatically
    reconciles them as ON_EXEAT.

    Args:
        house: Target House for roll call muster.
        session_type: RollCallSession.SessionType choice.
        inspection_date: Date of inspection (defaults to current date).
        conducted_by: HouseMaster conducting the muster.
        dormitory: Optional specific Dormitory block filter.
        gender: Dormitory gender included in the roster. A gender is inferred only
            when the selected dormitory or all current boarders make it unambiguous.
        academic_term: Current academic term (falls back to active term).
        notes: Optional session notes.

    Returns:
        RollCallSession: Newly created or existing in-progress session with populated entries.
    """
    _require_roll_call_entitlement()
    if inspection_date is None:
        inspection_date = timezone.localdate()

    if gender is None and dormitory is not None:
        gender = dormitory.gender
    if gender is None:
        active_boarder_genders = set(
            Student.objects.exclude(
                status=Student.EnrollmentStatus.COMPLETED
            )
            .filter(
                house=house,
                residency=Student.ResidencyStatus.BOARDING,
            )
            .values_list("gender", flat=True)
        )
        gender_map = {
            student_gender: dormitory_gender
            for student_gender, dormitory_gender
            in DORMITORY_GENDER_BY_STUDENT_GENDER.items()
        }
        matching_genders = {
            gender_map[student_gender]
            for student_gender in active_boarder_genders
            if student_gender in gender_map
        }
        if len(matching_genders) != 1:
            raise ValidationError(
                {"gender": "Select Boys or Girls before starting roll call."}
            )
        gender = matching_genders.pop()
    if gender not in Dormitory.GenderBlock.values:
        raise ValidationError(
            {"gender": "Select Boys or Girls before starting roll call."}
        )
    if dormitory is not None and dormitory.gender != gender:
        raise ValidationError(
            {"gender": "The selected dormitory belongs to a different gender."}
        )

    if academic_term is None:
        from core.services.calendar_guard import get_active_academic_term

        academic_term = get_active_academic_term()

    with transaction.atomic():
        # Serialize concurrent starts for this house. The row lock and the
        # partial unique constraint below both protect against duplicate
        # in-progress sessions.
        House.objects.select_for_update().get(pk=house.pk)

        existing_sessions = list(
            RollCallSession.objects.select_for_update()
            .filter(
                house=house,
                dormitory=dormitory,
                gender=gender,
                session_type=session_type,
                date=inspection_date,
                status=RollCallSession.Status.IN_PROGRESS,
            )
            .order_by("created_at")
        )
        active_session = None
        for candidate in existing_sessions:
            if candidate.is_expired:
                # Preserve the evidence instead of deleting it. Marking the
                # stale row EXPIRED also releases the partial unique constraint
                # so a fresh muster can start for the same slot.
                configured_minutes = getattr(
                    OperationalSettings.get_solo(),
                    "roll_call_timeout_minutes",
                    int(ROLL_CALL_SESSION_TIMEOUT.total_seconds() // 60),
                )
                candidate.status = RollCallSession.Status.EXPIRED
                note = (
                    "Automatically expired when a new muster was started after "
                    f"the configured {configured_minutes}-minute completion window."
                )
                candidate.notes = (
                    f"{candidate.notes.rstrip()}\n{note}"
                    if candidate.notes
                    else note
                )
                candidate.save(
                    update_fields=["status", "notes", "updated_at"]
                )
            elif active_session is None:
                active_session = candidate

        if active_session is not None:
            # The view uses this transient flag to explain that an already-open
            # muster was reused instead of implying that a new one was started.
            active_session.reused_existing = True
            return active_session

        session = RollCallSession.objects.create(
            house=house,
            dormitory=dormitory,
            gender=gender,
            academic_term=academic_term,
            session_type=session_type,
            date=inspection_date,
            conducted_by=conducted_by,
            created_by=created_by,
            status=RollCallSession.Status.IN_PROGRESS,
            notes=notes or "",
        )

        # 1. Fetch all boarding students in this jurisdiction
        students_qs = Student.objects.exclude(
            status=Student.EnrollmentStatus.COMPLETED
        ).filter(
            house=house,
            residency=Student.ResidencyStatus.BOARDING,
        )
        student_gender = {
            dormitory_gender: student_gender
            for student_gender, dormitory_gender
            in DORMITORY_GENDER_BY_STUDENT_GENDER.items()
        }[gender]
        students_qs = students_qs.filter(gender=student_gender)
        if dormitory:
            students_qs = students_qs.filter(dormitory=dormitory)

        students = list(students_qs.select_related("dormitory"))

        # 2. Check students with an unreturned gate departure or active sick-bay visit.
        student_ids = [student.pk for student in students]
        roll_call_started_at = timezone.now()
        active_student_ids_on_exeat = _active_exeat_student_ids(student_ids)
        active_student_ids_in_sick_bay = _active_sick_bay_student_ids(
            student_ids,
            at=roll_call_started_at,
        )

        # 3. Create attendance entries
        entries = []
        for student in students:
            if student.id in active_student_ids_on_exeat:
                entry_status = RollCallEntry.Status.ON_EXEAT
                entry_remarks = "Active Gate Exeat (Departed)"
                status_source = RollCallEntry.StatusSource.GATE
            elif student.id in active_student_ids_in_sick_bay:
                entry_status = RollCallEntry.Status.INFIRMARY
                entry_remarks = "Open Sick Bay Visit"
                status_source = RollCallEntry.StatusSource.SICK_BAY
            else:
                entry_status = RollCallEntry.Status.UNMARKED
                entry_remarks = ""
                status_source = RollCallEntry.StatusSource.STAFF

            entries.append(
                RollCallEntry(
                    session=session,
                    student=student,
                    status=entry_status,
                    status_source=status_source,
                    remarks=entry_remarks,
                )
            )

        if entries:
            RollCallEntry.objects.bulk_create(entries)

    return session


def update_entry_status(
    entry: RollCallEntry,
    new_status: str,
    remarks: Optional[str] = None,
    updated_by=None,
    status_source: Optional[str] = None,
) -> RollCallEntry:
    """
    Updates the attendance status of a single student entry within an active session.

    Args:
        entry: Target RollCallEntry.
        new_status: One of RollCallEntry.Status choices.
        remarks: Optional updated remarks.

    Returns:
        RollCallEntry: Saved and updated entry.

    Raises:
        ValueError: If the parent session is already finalized/completed.
    """
    _require_roll_call_entitlement()
    if new_status not in RollCallEntry.Status.values:
        raise ValueError(f"Invalid roll call status: {new_status}")
    status_source = status_source or RollCallEntry.StatusSource.STAFF
    if status_source not in RollCallEntry.StatusSource.values:
        raise ValueError(f"Invalid roll call status source: {status_source}")
    with transaction.atomic():
        session = RollCallSession.objects.select_for_update().get(pk=entry.session_id)
        _reject_voided(session)
        if session.status == RollCallSession.Status.COMPLETED:
            raise ValueError(
                "Cannot modify attendance records in a finalized roll call session."
            )
        if session.is_expired:
            raise ValueError("This roll call session has expired.")

        if new_status == RollCallEntry.Status.PRESENT:
            _ensure_not_blocked_from_present(entry.student_id)
        elif new_status == RollCallEntry.Status.ON_EXEAT:
            _ensure_on_exeat_is_true(entry.student_id)

        previous_status = entry.status
        entry.session = session
        entry.status = new_status
        entry.remarks = (remarks or "").strip()
        entry.status_source = status_source
        update_fields = ["status", "status_source", "remarks", "updated_at"]
        if entry.gate_conflict_at and not entry.gate_conflict_reviewed_at:
            entry.gate_conflict_reviewed_at = timezone.now()
            entry.gate_conflict_reviewed_by = updated_by
            update_fields.extend(
                ["gate_conflict_reviewed_at", "gate_conflict_reviewed_by"]
            )
        entry.save(update_fields=update_fields)

        if new_status == RollCallEntry.Status.ABSENT:
            if previous_status != RollCallEntry.Status.ABSENT:
                RollCallAbsenceFollowUp.objects.create(
                    entry=entry,
                    reported_by=updated_by,
                )
        else:
            is_authorized_exception = new_status in (
                RollCallEntry.Status.ON_EXEAT,
                RollCallEntry.Status.INFIRMARY,
                RollCallEntry.Status.OFFICIAL_ACTIVITY,
            )
            resolve_pending_absence_follow_ups(
                entry,
                (
                    RollCallAbsenceFollowUp.Status.EXCUSED
                    if is_authorized_exception
                    else RollCallAbsenceFollowUp.Status.CORRECTED
                ),
                updated_by,
                (
                    (remarks or "").strip()
                    if is_authorized_exception
                    else (
                        f"Attendance changed from {previous_status} to {new_status} "
                        "before the absence was confirmed."
                    )
                ),
                new_status,
            )
            if previous_status == RollCallEntry.Status.ABSENT and updated_by:
                mark_roll_call_infraction_corrected(
                    entry,
                    new_status,
                    updated_by,
                )
    return entry


def apply_roll_call_mark_with_idempotency(
    entry,
    new_status,
    *,
    remarks=None,
    updated_by=None,
    operation_key=None,
):
    """Apply a roll-call mark once for a client operation key."""
    if not operation_key:
        return update_entry_status(
            entry,
            new_status,
            remarks=remarks,
            updated_by=updated_by,
        ), False

    digest = hashlib.sha256(operation_key.encode("utf-8")).hexdigest()
    with transaction.atomic():
        locked_entry = (
            RollCallEntry.objects.select_for_update()
            .select_related("session")
            .get(pk=entry.pk)
        )
        replay = (
            RollCallMarkIdempotency.objects.select_for_update()
            .filter(entry=locked_entry, operation_key=digest)
            .first()
        )
        if replay is not None:
            replayed_status = replay.status
            replayed_remarks = replay.remarks or ""
            if replayed_status != new_status or replayed_remarks != (remarks or "").strip():
                raise ValueError(
                    "Idempotency-Key was already used with different roll-call payload."
                )
            return locked_entry, True

        updated_entry = update_entry_status(
            locked_entry,
            new_status,
            remarks=remarks,
            updated_by=updated_by,
        )
        try:
            RollCallMarkIdempotency.objects.create(
                entry=locked_entry,
                operation_key=digest,
                status=new_status,
                remarks=(remarks or "").strip(),
                actor=updated_by,
            )
        except IntegrityError:
            existing = RollCallMarkIdempotency.objects.filter(
                entry=locked_entry,
                operation_key=digest,
            ).first()
            if existing is None:
                raise
            if existing.status != new_status or (existing.remarks or "") != (remarks or "").strip():
                raise ValueError(
                    "Idempotency-Key was already used with different roll-call payload."
                )
            return locked_entry, True
        return updated_entry, False


def reconcile_sick_bay_visit_with_roll_calls(visit: SickBayVisit) -> int:
    """Mark unverified entries Infirmary when an open visit begins during roll call."""
    student = visit.student
    if visit.checked_out_at is not None or not student.house_id:
        return 0

    reconciled = 0
    with transaction.atomic():
        sessions = _active_same_day_sessions_for_student(
            student, visit.checked_in_at
        )
        if not sessions:
            return 0
        entries = (
            RollCallEntry.objects.select_for_update()
            .filter(
                session__in=sessions,
                student=student,
                status__in=(
                    RollCallEntry.Status.UNMARKED,
                    RollCallEntry.Status.ABSENT,
                ),
            )
            .select_related("session")
        )
        for entry in entries:
            update_entry_status(
                entry,
                RollCallEntry.Status.INFIRMARY,
                remarks="Open Sick Bay Visit",
                updated_by=visit.checked_in_by,
                status_source=RollCallEntry.StatusSource.SICK_BAY,
            )
            reconciled += 1
    return reconciled


def resolve_pending_absence_follow_ups(
    entry: RollCallEntry,
    resolution: str,
    resolved_by,
    resolution_note: str,
    resulting_status: str = "",
) -> int:
    """Resolve any pending absence reviews while preserving who changed them and why."""
    return entry.absence_follow_ups.filter(
        status=RollCallAbsenceFollowUp.Status.PENDING
    ).update(
        status=resolution,
        resolved_by=resolved_by,
        resolved_at=timezone.now(),
        resolution_note=resolution_note,
        resulting_status=resulting_status,
        updated_at=timezone.now(),
    )


def complete_roll_call_session(session: RollCallSession) -> RollCallSession:
    """Finalize a session only after every roster entry has been verified."""
    _require_roll_call_entitlement()
    with transaction.atomic():
        locked_session = RollCallSession.objects.select_for_update().get(pk=session.pk)
        if locked_session.status == RollCallSession.Status.COMPLETED:
            return locked_session
        _reject_voided(locked_session)
        if locked_session.is_expired:
            raise ValueError("This roll call session has expired.")

        unmarked_count = locked_session.entries.filter(
            status=RollCallEntry.Status.UNMARKED
        ).count()
        if unmarked_count:
            raise ValueError(
                f"Cannot finalize roll call: {unmarked_count} "
                "student(s) are still unmarked."
            )

        unreviewed_conflict_count = locked_session.entries.filter(
            gate_conflict_at__isnull=False,
            gate_conflict_reviewed_at__isnull=True,
        ).count()
        if unreviewed_conflict_count:
            raise ValueError(
                f"Cannot finalize roll call: {unreviewed_conflict_count} "
                "gate/roll-call discrepancy(s) still need review."
            )

        locked_session.status = RollCallSession.Status.COMPLETED
        locked_session.save(update_fields=["status", "updated_at"])
        return locked_session


def void_roll_call_session(session: RollCallSession, actor=None) -> RollCallSession:
    """
    Withdraw a roll call session, keeping its attendance rows and leaving an audit trail.

    Args:
        session: Target RollCallSession.
        actor: User withdrawing the session, recorded on the audit event.

    Returns:
        RollCallSession: The same session, now VOIDED, or unchanged if already voided.
    """
    _require_roll_call_entitlement()
    with transaction.atomic():
        locked_session = (
            RollCallSession.objects.select_for_update().get(pk=session.pk)
        )
        if locked_session.status == RollCallSession.Status.VOIDED:
            return locked_session

        previous_status = locked_session.status
        locked_session.status = RollCallSession.Status.VOIDED
        locked_session.save(update_fields=["status", "updated_at"])
        entries_retained = locked_session.entries.count()
        AuditEvent.record(
            actor=actor,
            action=AuditEvent.Action.ROLL_CALL_SESSION_VOIDED,
            target_type="RollCallSession",
            target_id=locked_session.pk,
            summary=(
                f"Roll call for {locked_session.house.name} on "
                f"{locked_session.date} was voided; "
                f"{entries_retained} attendance records retained."
            ),
            before={"status": previous_status},
            after={
                "status": locked_session.status,
                "entries_retained": entries_retained,
            },
        )
    return locked_session


def mark_all_present(session: RollCallSession) -> int:
    """
    Marks unmarked entries PRESENT. Every mark staff have already made, absences
    included, and unresolved gate discrepancies stay as they are.

    Args:
        session: Active RollCallSession.

    Returns:
        int: Number of entries updated. Returns 0 if session is already finalized.
    """
    _require_roll_call_entitlement()
    # Guard: prevent bulk mutations on finalized sessions
    if session.status == RollCallSession.Status.COMPLETED:
        return 0

    with transaction.atomic():
        locked_session = RollCallSession.objects.select_for_update().get(pk=session.pk)
        if locked_session.status == RollCallSession.Status.COMPLETED:
            return 0
        _reject_voided(locked_session)
        if locked_session.is_expired:
            raise ValueError("This roll call session has expired.")

        eligible_entries = list(
            locked_session.entries.filter(status=RollCallEntry.Status.UNMARKED)
            .filter(
                Q(gate_conflict_at__isnull=True)
                | Q(gate_conflict_reviewed_at__isnull=False)
            )
            .select_related("student", "session")
        )
        protected_student_ids = _active_exeat_student_ids(
            [entry.student_id for entry in eligible_entries]
        ).union(
            _active_sick_bay_student_ids(
                [entry.student_id for entry in eligible_entries]
            )
        )
        eligible_entries = [
            entry
            for entry in eligible_entries
            if entry.student_id not in protected_student_ids
        ]
        if not eligible_entries:
            return 0

        eligible_ids = [entry.pk for entry in eligible_entries]
        RollCallEntry.objects.filter(pk__in=eligible_ids).update(
            status=RollCallEntry.Status.PRESENT,
            status_source=RollCallEntry.StatusSource.STAFF,
            updated_at=timezone.now(),
        )
        return len(eligible_ids)


def convert_absence_to_disciplinary_record(
    entry: RollCallEntry,
    logged_by: Optional[HouseMaster] = None,
    follow_up: Optional[RollCallAbsenceFollowUp] = None,
) -> tuple[DisciplinaryRecord, bool]:
    """
    Creates one linked conduct record for an unexcused roll-call absence.

    Args:
        entry: RollCallEntry marked as ABSENT.
        logged_by: Optional HouseMaster logging the infraction.

    Returns:
        tuple: The conduct record and whether it was newly created.
    """
    _require_roll_call_entitlement()
    if entry.status != RollCallEntry.Status.ABSENT:
        raise ValueError(
            "Only an absent roll-call entry can be logged as an infraction."
        )

    staff = logged_by or entry.session.conducted_by
    if not staff:
        staff = HouseMaster.objects.filter(house=entry.session.house).first()

    if follow_up is None:
        follow_up = (
            entry.absence_follow_ups.filter(
                status=RollCallAbsenceFollowUp.Status.CONFIRMED
            )
            .order_by("-resolved_at")
            .first()
        )
    if (
        follow_up is None
        or follow_up.status != RollCallAbsenceFollowUp.Status.CONFIRMED
    ):
        raise ValueError(
            "An absence must be reviewed and confirmed before it is logged."
        )

    # The incident goes under the student's own term, which saving fills in. A
    # closed roll-call term is passed on so that saving still refuses it.
    term = entry.session.academic_term
    if term is not None and term.is_current and term.academic_year.is_current:
        term = None
    record, created = DisciplinaryRecord.objects.get_or_create(
        roll_call_follow_up=follow_up,
        defaults={
            "roll_call_entry": entry,
            "student": entry.student,
            "academic_term": term,
            "offense": f"Missing {entry.session.get_session_type_display()}",
            "description": (
                f"Student was marked absent (unexcused) during the {entry.session.get_session_type_display()} "
                f"roll call on {entry.session.date} for {entry.session.house.name}. "
                f"Confirmed after review: {follow_up.resolution_note}"
            ),
            "severity": DisciplinaryRecord.Severity.MINOR,
            "action_taken": "Internal campus gating / House duty reprimand",
            "logged_by": staff,
            "logged_by_user": follow_up.resolved_by,
        },
    )
    return record, created


def mark_roll_call_infraction_corrected(
    entry: RollCallEntry,
    new_status: str,
    corrected_by,
) -> bool:
    """Retain a linked infraction and record that its roll-call status was corrected."""
    records = DisciplinaryRecord.objects.filter(
        roll_call_entry=entry,
        corrected_at__isnull=True,
    )
    if not records.exists():
        return False

    actor_name = corrected_by.get_full_name() or corrected_by.get_username()
    correction_note = (
        f"Roll-call status was changed from Absent to {new_status} by {actor_name}. "
        "The original conduct record is retained for audit and is not counted as an active incident."
    )
    records.update(
        corrected_at=timezone.now(),
        corrected_by=corrected_by,
        correction_note=correction_note,
        updated_at=timezone.now(),
    )
    return True


def resolve_absence_follow_up(
    follow_up: RollCallAbsenceFollowUp,
    resolution: str,
    resolved_by,
    resolution_note: str,
    resulting_status: str = "",
    logged_by: Optional[HouseMaster] = None,
) -> Optional[DisciplinaryRecord]:
    """Resolve a pending absence; only confirmed unexcused cases create conduct records."""
    _require_roll_call_entitlement()
    if resolution not in (
        RollCallAbsenceFollowUp.Status.CONFIRMED,
        RollCallAbsenceFollowUp.Status.EXCUSED,
        RollCallAbsenceFollowUp.Status.CORRECTED,
    ):
        raise ValueError("Choose a valid absence follow-up resolution.")
    if not resolution_note.strip():
        raise ValueError("Enter a brief note explaining the follow-up decision.")
    if resolution != RollCallAbsenceFollowUp.Status.CONFIRMED:
        allowed_statuses = {
            RollCallEntry.Status.PRESENT,
            RollCallEntry.Status.ON_EXEAT,
            RollCallEntry.Status.INFIRMARY,
            RollCallEntry.Status.OFFICIAL_ACTIVITY,
        }
        if resulting_status not in allowed_statuses:
            raise ValueError("Choose a verified attendance status for this resolution.")
        if (
            resolution == RollCallAbsenceFollowUp.Status.EXCUSED
            and resulting_status == RollCallEntry.Status.PRESENT
        ):
            raise ValueError(
                "An authorized absence must use an excused attendance status."
            )

    with transaction.atomic():
        locked_session = RollCallSession.objects.select_for_update().get(
            pk=follow_up.entry.session_id
        )
        # Confirming an absence changes no mark, so it stays possible once roll
        # call is closed. Any other answer changes a locked mark, which takes an
        # audited correction (F-12 in the audit report).
        _reject_voided(locked_session)
        has_approved_absent_correction = RollCallCorrection.objects.filter(
            entry=follow_up.entry,
            status=RollCallCorrection.Status.APPROVED,
            requested_status=RollCallEntry.Status.ABSENT,
        ).exists()
        if (
            resolution != RollCallAbsenceFollowUp.Status.CONFIRMED
            and not has_approved_absent_correction
        ):
            if locked_session.status == RollCallSession.Status.COMPLETED:
                raise ValueError(
                    "Cannot resolve an absence on a completed roll call session; "
                    "its marks are locked. Request a correction to change this one."
                )
            if locked_session.is_expired:
                raise ValueError(
                    "Cannot resolve an absence on an expired roll call session; "
                    "its marks are locked. Request a correction to change this one."
                )
        locked_follow_up = (
            RollCallAbsenceFollowUp.objects.select_for_update()
            .select_related("entry__session", "entry__student")
            .get(pk=follow_up.pk)
        )
        if locked_follow_up.status != RollCallAbsenceFollowUp.Status.PENDING:
            raise ValueError("This absence follow-up has already been resolved.")
        if locked_follow_up.entry.status != RollCallEntry.Status.ABSENT:
            raise ValueError("The roll-call entry is no longer marked absent.")
        if (
            resolution != RollCallAbsenceFollowUp.Status.CONFIRMED
            and resulting_status == RollCallEntry.Status.PRESENT
        ):
            _ensure_not_blocked_from_present(locked_follow_up.entry.student_id)
        elif (
            resolution != RollCallAbsenceFollowUp.Status.CONFIRMED
            and resulting_status == RollCallEntry.Status.ON_EXEAT
        ):
            _ensure_on_exeat_is_true(locked_follow_up.entry.student_id)

        locked_follow_up.status = resolution
        locked_follow_up.resolved_by = resolved_by
        locked_follow_up.resolved_at = timezone.now()
        locked_follow_up.resolution_note = resolution_note.strip()
        locked_follow_up.resulting_status = resulting_status
        locked_follow_up.save(
            update_fields=[
                "status",
                "resolved_by",
                "resolved_at",
                "resolution_note",
                "resulting_status",
                "updated_at",
            ]
        )

        if resolution != RollCallAbsenceFollowUp.Status.CONFIRMED:
            entry = locked_follow_up.entry
            entry.status = resulting_status
            entry.status_source = RollCallEntry.StatusSource.STAFF
            entry.remarks = resolution_note.strip()
            RollCallEntry.objects.filter(pk=entry.pk).update(
                status=entry.status,
                status_source=entry.status_source,
                remarks=entry.remarks,
                updated_at=timezone.now(),
            )
            entry.refresh_from_db()
            mark_roll_call_infraction_corrected(
                entry,
                resulting_status,
                resolved_by,
            )
            return None

        return convert_absence_to_disciplinary_record(
            locked_follow_up.entry,
            logged_by=logged_by,
            follow_up=locked_follow_up,
        )[0]


def reconcile_gate_departure_with_roll_calls(
    exeat: Exeat,
    movement: Optional[ExeatMovement] = None,
    *,
    departed_at=None,
    source_label: str = "Gate departure",
) -> int:
    """Reconcile gate departures into active roll calls without overwriting staff marks."""
    student = exeat.student
    departure_at = departed_at or (
        movement.actual_departure if movement is not None else None
    )
    if not departure_at or not student.house_id:
        return 0

    reconciled = 0
    with transaction.atomic():
        sessions = _active_same_day_sessions_for_student(student, departure_at)
        if not sessions:
            return 0
        timestamp_text = _format_local_timestamp(departure_at)
        for entry in (
            RollCallEntry.objects.select_for_update()
            .filter(
                session__in=sessions,
                student=student,
            )
            .select_related("session")
        ):
            if entry.status == RollCallEntry.Status.UNMARKED:
                entry.status = RollCallEntry.Status.ON_EXEAT
                entry.status_source = RollCallEntry.StatusSource.GATE
                entry.remarks = f"{source_label} recorded at {timestamp_text}."
                entry.save(
                    update_fields=["status", "status_source", "remarks", "updated_at"]
                )
                reconciled += 1
            elif entry.status != RollCallEntry.Status.ON_EXEAT:
                entry.gate_conflict_at = departure_at
                entry.gate_conflict_note = (
                    f"{source_label} was recorded while roll call showed "
                    f"{entry.get_status_display()}. Review both records; attendance was not changed automatically."
                )
                entry.gate_conflict_reviewed_at = None
                entry.gate_conflict_reviewed_by = None
                entry.save(
                    update_fields=[
                        "gate_conflict_at",
                        "gate_conflict_note",
                        "gate_conflict_reviewed_at",
                        "gate_conflict_reviewed_by",
                        "updated_at",
                    ]
                )
    return reconciled


def _reset_auto_excused_entries_for_student(
    student: Student,
    event_at,
    *,
    expected_status: str,
    expected_source: str,
    remark: str,
) -> int:
    """Reset auto-excused entries when a student returns mid-session so staff verify presence."""
    if not event_at or not student.house_id:
        return 0

    updated = 0
    with transaction.atomic():
        if (
            expected_status == RollCallEntry.Status.ON_EXEAT
            and student.pk in _active_exeat_student_ids([student.pk])
        ):
            return 0
        if (
            expected_status == RollCallEntry.Status.INFIRMARY
            and student.pk in _active_sick_bay_student_ids([student.pk])
        ):
            return 0

        sessions = _active_same_day_sessions_for_student(student, event_at)
        if not sessions:
            return 0

        fallback_status = RollCallEntry.Status.UNMARKED
        fallback_source = RollCallEntry.StatusSource.STAFF
        fallback_remark = remark
        if (
            expected_status == RollCallEntry.Status.ON_EXEAT
            and student.pk in _active_sick_bay_student_ids([student.pk])
        ):
            fallback_status = RollCallEntry.Status.INFIRMARY
            fallback_source = RollCallEntry.StatusSource.SICK_BAY
            fallback_remark = "Open Sick Bay Visit"
        elif (
            expected_status == RollCallEntry.Status.INFIRMARY
            and student.pk in _active_exeat_student_ids([student.pk])
        ):
            fallback_status = RollCallEntry.Status.ON_EXEAT
            fallback_source = RollCallEntry.StatusSource.GATE
            fallback_remark = "Active Gate Exeat (Departed)"

        for entry in (
            RollCallEntry.objects.select_for_update()
            .filter(
                session__in=sessions,
                student=student,
                status=expected_status,
                status_source=expected_source,
            )
            .select_related("session")
        ):
            entry.status = fallback_status
            entry.status_source = fallback_source
            entry.remarks = fallback_remark
            entry.save(
                update_fields=["status", "status_source", "remarks", "updated_at"]
            )
            updated += 1
    return updated


def reconcile_exeat_return_with_roll_calls(
    exeat: Exeat, returned_at=None
) -> int:
    """Reset auto-marked On Exeat entries to Unmarked if the student returns mid-session."""
    if returned_at is None:
        return 0
    timestamp_text = _format_local_timestamp(returned_at)
    return _reset_auto_excused_entries_for_student(
        exeat.student,
        returned_at,
        expected_status=RollCallEntry.Status.ON_EXEAT,
        expected_source=RollCallEntry.StatusSource.GATE,
        remark=f"Gate return recorded at {timestamp_text}; verify dorm presence.",
    )


def reconcile_sick_bay_checkout_with_roll_calls(visit: SickBayVisit) -> int:
    """Reset auto-marked Infirmary entries to Unmarked if checked out mid-session."""
    if visit.checked_out_at is None:
        return 0
    timestamp_text = _format_local_timestamp(visit.checked_out_at)
    return _reset_auto_excused_entries_for_student(
        visit.student,
        visit.checked_out_at,
        expected_status=RollCallEntry.Status.INFIRMARY,
        expected_source=RollCallEntry.StatusSource.SICK_BAY,
        remark=f"Sick-bay checkout recorded at {timestamp_text}; verify dorm presence.",
    )
