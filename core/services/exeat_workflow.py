"""Audited exeat scheduling and emergency/medical authorization workflows."""

from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from core.models import (
    AuditEvent,
    Exeat,
    ExeatConfirmation,
    ExeatMovement,
    ExeatReconciliation,
    ExeatReview,
    ExeatScheduleChange,
    SMSDelivery,
    StaffNotification,
    StaffRole,
    UserProfile,
    get_user_profile,
)
from core.services.calendar_guard import assert_active_term
from core.services.guardian_decisions import guardian_rejected
from core.services.exeat_policy import (
    ensure_required_confirmations,
    evaluate_exeat_policy,
    resolve_category,
)
from core.services.headmaster import (
    can_give_second_approval,
    final_approver_role,
    is_headmaster,
)
from core.services.exeat_times import (
    night_window_message,
    validate_exeat_not_in_past,
    validate_exeat_schedule,
)
from core.services.sms import enqueue_exeat_event_sms


MAX_BULK_APPROVALS = 100


def _display_name(user):
    return user.get_full_name() or user.get_username()


OWN_REQUEST_MESSAGE = (
    "You made this request, so someone else must approve it. You can withdraw it."
)


def _notify_roles(*, roles, student, kind, title, message, url=""):
    from core.permissions import users_who_may_see

    profiles = UserProfile.objects.filter(
        role__in=roles,
        user__is_active=True,
    ).select_related("user")
    notifications = []
    for user in users_who_may_see([profile.user for profile in profiles], student):
        notifications.append(
            StaffNotification(
                user=user,
                kind=kind,
                title=title,
                message=message,
                url=url,
            )
        )
    if notifications:
        StaffNotification.objects.bulk_create(notifications)
    return len(notifications)


MEDICAL_SIGN_OFF = "medical"


def needs_another_approver(user, exeat) -> bool:
    """Whether ``user`` made this ordinary request and so cannot approve it (D37)."""
    profile = get_user_profile(user)
    return bool(profile and profile.must_leave_to_another_approver(exeat))


def missing_sign_offs(exeat, *, actor=None):
    """Return ``{type: status}`` for the sign-offs still blocking approval (D14).

    Give ``actor`` to leave out the medical sign-off that a medical lead's own
    approval records. A declined sign-off always blocks until it is changed.
    """
    category = resolve_category(exeat)
    required = category.required_confirmation_roles if category else []
    statuses = dict(exeat.confirmations.values_list("confirmation_type", "status"))
    missing = {}
    for name in required:
        name = str(name or "").strip().lower()
        status = statuses.get(name, ExeatConfirmation.Status.PENDING)
        if name and status != ExeatConfirmation.Status.CONFIRMED:
            missing[name] = status
    if (
        actor is not None
        and exeat.exeat_type == Exeat.ExeatType.MEDICAL
        and missing.get(MEDICAL_SIGN_OFF) == ExeatConfirmation.Status.PENDING
    ):
        profile = get_user_profile(actor)
        if profile is not None and profile.is_medical:
            del missing[MEDICAL_SIGN_OFF]
    return missing


def missing_sign_offs_message(missing):
    """Name the missing sign-offs, marking any that were declined."""
    names = [
        name.title()
        + (" (declined)" if status == ExeatConfirmation.Status.DECLINED else "")
        for name, status in missing.items()
    ]
    return f"Sign-off needed before approval: {', '.join(names)}."


@transaction.atomic
def decide_exeat_confirmation(exeat, *, confirmation_type, status, actor, notes=""):
    """Record a sign-off the exeat's category requires, while it is pending."""
    confirmation_type = str(confirmation_type or "").strip().lower()
    if status not in (
        ExeatConfirmation.Status.CONFIRMED,
        ExeatConfirmation.Status.DECLINED,
    ):
        raise ValueError("Confirmation must be confirmed or declined.")

    locked = Exeat.objects.select_for_update(of=("self",)).get(pk=exeat.pk)
    if locked.status != Exeat.Status.PENDING:
        raise ValueError(
            "A sign-off can only be given or changed while the request is pending."
        )
    ensure_required_confirmations(locked)
    confirmation = exeat.confirmations.select_for_update().filter(
        confirmation_type=confirmation_type
    ).first()
    if confirmation is None:
        raise ValueError("This exeat does not require that confirmation.")

    from core.permissions import can_sign_off_exeat

    if not can_sign_off_exeat(actor, exeat, confirmation_type):
        if confirmation_type == "teacher":
            raise ValueError(
                "You may only confirm passes for students in your assigned classes."
            )
        raise ValueError("This account is not authorized to give this confirmation.")

    previous_status = confirmation.status
    confirmation.status = status
    confirmation.confirmed_by = actor
    confirmation.confirmed_at = timezone.now() if status == ExeatConfirmation.Status.CONFIRMED else None
    confirmation.notes = str(notes or "").strip()
    confirmation.save()

    policy = evaluate_exeat_policy(exeat)
    exeat.policy_evaluation = policy
    exeat.save(update_fields=["policy_evaluation"])
    AuditEvent.record(
        actor=actor,
        action=AuditEvent.Action.ADMIN_EDIT,
        target_type="ExeatConfirmation",
        target_id=confirmation.pk,
        summary=(
            f"{status.title()} confirmation '{confirmation_type}' "
            f"for {exeat.exeat_number}"
        ),
        before={"status": previous_status},
        after={
            "status": status,
            "confirmation_type": confirmation_type,
            "notes": confirmation.notes,
        },
    )
    return confirmation, policy


@transaction.atomic
def cancel_exeat(exeat, *, actor):
    """Cancel a pass only if no gate movement has been recorded."""
    locked = Exeat.objects.select_for_update(of=("self",)).get(pk=exeat.pk)
    if locked.status not in (Exeat.Status.PENDING, Exeat.Status.APPROVED):
        raise ValueError("Only pending or approved passes can be cancelled.")
    if ExeatReconciliation.objects.filter(exeat=locked).exists():
        raise ValueError("A reconciled exeat pass cannot be cancelled.")
    movement = ExeatMovement.objects.filter(exeat=locked).first()
    if movement and movement.actual_departure:
        raise ValueError(
            "An exeat pass cannot be cancelled after gate departure has been recorded."
        )
    try:
        assert_active_term(locked.academic_term)
    except ValidationError as error:
        raise ValueError(error.messages[0]) from error

    return _void_exeat(locked, actor=actor, verb="Cancelled")


@transaction.atomic
def withdraw_exeat(exeat, *, actor):
    """Let the person who asked for a pass take the request back (D31)."""
    locked = Exeat.objects.select_for_update(of=("self",)).get(pk=exeat.pk)
    if locked.created_by_id != actor.pk:
        raise ValueError("Only the person who made this request can withdraw it.")
    if locked.status != Exeat.Status.PENDING:
        raise ValueError(
            "This request has already been decided, so it can no longer be withdrawn."
        )
    # No term check, as for a rejection: a request left over from a closed term
    # would otherwise stay in the queue.
    return _void_exeat(locked, actor=actor, verb="Withdrew")


def _void_exeat(locked, *, actor, verb):
    previous_status = locked.status
    locked.status = Exeat.Status.CANCELLED
    locked.decision_actor_name_snapshot = (
        actor.get_full_name() or actor.get_username()
    )
    locked.save()
    AuditEvent.record(
        actor=actor,
        action=AuditEvent.Action.EXEAT_CANCELLED,
        target_type="Exeat",
        target_id=locked.pk,
        summary=f"{verb} {locked.exeat_number}",
        before={"status": previous_status},
        after={"status": Exeat.Status.CANCELLED},
    )
    enqueue_exeat_event_sms(locked, SMSDelivery.EventType.CANCELLED)
    return locked


@transaction.atomic
def reject_exeat(exeat, *, actor, remarks):
    """Reject a pending pass with a complete, centralized audit state."""
    remarks = (remarks or "").strip()
    if not remarks:
        raise ValueError("A rejection reason is required.")

    locked = (
        Exeat.objects.select_for_update(of=("self",))
        .select_related("student", "student__house")
        .get(pk=exeat.pk)
    )
    if locked.status != Exeat.Status.PENDING:
        raise ValueError("Only pending requests can be rejected.")
    # No term check: a request left over from a closed term cannot be approved,
    # so rejecting it is the only way to clear it from the queue (D15).

    locked.status = Exeat.Status.REJECTED
    locked.approved_by = None
    locked.approved_by_user = actor
    locked.approval_remarks = remarks
    locked.decided_at = timezone.now()
    locked.save()
    AuditEvent.record(
        actor=actor,
        action=AuditEvent.Action.EXEAT_REJECTED,
        target_type="Exeat",
        target_id=locked.pk,
        summary=f"Rejected {locked.exeat_number}",
        before={"status": Exeat.Status.PENDING},
        after={
            "status": Exeat.Status.REJECTED,
            "rejection_reason": remarks,
        },
    )
    enqueue_exeat_event_sms(locked, SMSDelivery.EventType.REJECTED)
    return locked


@transaction.atomic
def reschedule_exeat(exeat, *, new_departure, new_return, reason, actor):
    """Change an approved/pending pass's travel window and preserve the old one.

    The original dates are copied into ``ExeatScheduleChange`` before the pass is
    updated.  A pass with any recorded gate movement or reconciliation cannot be
    rescheduled; use the reconciliation/correction workflow instead.  An approved
    pass may only move to dates the school's exeat rules allow (D41); a pending
    one is checked when it is approved.  The parent is told the new dates.
    """
    reason = (reason or "").strip()
    if not reason:
        raise ValueError("Record why the exeat schedule is changing.")

    locked = (
        Exeat.objects.select_for_update(of=("self",))
        .select_related("student", "movement", "reconciliation")
        .get(pk=exeat.pk)
    )
    if locked.status not in (Exeat.Status.PENDING, Exeat.Status.APPROVED):
        raise ValueError("Only pending or approved passes can be rescheduled.")
    if hasattr(locked, "movement") and (
        locked.movement.actual_departure or locked.movement.actual_return
    ):
        raise ValueError(
            "A pass with recorded gate movement cannot be rescheduled. "
            "Use the reconciliation or correction process."
        )
    if ExeatReconciliation.objects.filter(exeat=locked).exists():
        raise ValueError("A reconciled pass cannot be rescheduled.")
    allow_night_pending = locked.status == Exeat.Status.PENDING and (
        locked.exeat_type == Exeat.ExeatType.EMERGENCY
        or (
            getattr(locked, "category", None)
            and getattr(locked.category, "allows_restricted_override", False)
        )
    )
    try:
        validate_exeat_schedule(
            new_departure,
            new_return,
            category=getattr(locked, "category", None),
            is_emergency_override=locked.is_emergency_override,
            allow_night_pending=allow_night_pending,
        )
        validate_exeat_not_in_past(new_departure, new_return)
    except ValidationError as error:
        message = " ".join(error.messages)
        if "night" in message.lower() or "scheduled" in message.lower():
            raise ValueError(night_window_message()) from error
        raise ValueError(message) from error

    previous = {
        "expected_departure": locked.expected_departure,
        "expected_return": locked.expected_return,
    }
    authorized_conflicts = {
        conflict.get("id")
        for conflict in (locked.policy_evaluation or {}).get("conflicts", [])
    }
    locked.expected_departure = new_departure
    locked.expected_return = new_return
    policy = evaluate_exeat_policy(locked)
    if locked.status == Exeat.Status.APPROVED and not locked.is_emergency_override:
        # An exception covers only the restricted periods it was given for.
        needs_new_exception = policy["status"] == "allowed_with_override" and any(
            conflict["id"] not in authorized_conflicts
            for conflict in policy["conflicts"]
        )
        if not policy["allowed"] or needs_new_exception:
            refusal = (
                "They fall in another restricted period."
                if needs_new_exception
                else policy["reason"]
            )
            raise ValueError(
                f"This approved pass cannot move to these dates. {refusal} "
                "Choose other dates, or cancel this pass and make a new request."
            )
    locked.policy_evaluation = policy

    change = ExeatScheduleChange(
        exeat=locked,
        change_type=ExeatScheduleChange.ChangeType.RESCHEDULE,
        previous_departure=previous["expected_departure"],
        previous_return=previous["expected_return"],
        new_departure=new_departure,
        new_return=new_return,
        reason=reason,
        changed_by=actor if getattr(actor, "is_authenticated", False) else None,
    )
    change.save()

    previous_guardian_expires_at = locked.guardian_decision_expires_at
    guardian_link_refreshed = False
    if (
        locked.status == Exeat.Status.PENDING
        and not locked.guardian_decision
        and locked.guardian_decision_token_hash
    ):
        # Keep pending guardian consent links aligned with the updated departure window.
        ttl_hours = getattr(settings, "GUARDIAN_DECISION_TTL_HOURS", 48)
        locked.guardian_decision_expires_at = min(
            timezone.now() + timedelta(hours=ttl_hours),
            new_departure,
        )
        guardian_link_refreshed = True

    locked.save()

    before_payload = {
        key: value.isoformat() if value else None
        for key, value in previous.items()
    }
    after_payload = {
        "expected_departure": new_departure.isoformat(),
        "expected_return": new_return.isoformat(),
    }
    if guardian_link_refreshed:
        before_payload["guardian_decision_expires_at"] = (
            previous_guardian_expires_at.isoformat()
            if previous_guardian_expires_at
            else None
        )
        after_payload["guardian_decision_expires_at"] = (
            locked.guardian_decision_expires_at.isoformat()
            if locked.guardian_decision_expires_at
            else None
        )

    AuditEvent.record(
        actor=actor,
        action=AuditEvent.Action.EXEAT_RESCHEDULED,
        target_type="Exeat",
        target_id=locked.pk,
        summary=f"Rescheduled {locked.exeat_number}: {reason}",
        before=before_payload,
        after=after_payload,
        metadata={
            "guardian_decision_at_reschedule": locked.guardian_decision or None,
            "guardian_link_expiry_refreshed": guardian_link_refreshed,
        },
    )
    enqueue_exeat_event_sms(
        locked,
        SMSDelivery.EventType.RESCHEDULED,
        occurrence_key=str(change.pk),
    )
    return change


def _assert_return_not_passed(exeat):
    """Refuse to approve a pass the gate would already treat as expired."""
    if exeat.expected_return <= timezone.now():
        raise ValueError(
            "This request's return time has passed. Reschedule it before approving."
        )


@transaction.atomic
def approve_exeat(
    exeat,
    *,
    actor,
    approved_by=None,
    remarks=None,
    policy_override_reason=None,
):
    """Approve one ordinary pass and create its movement and SMS outbox rows."""
    locked = (
        Exeat.objects.select_for_update(of=("self",))
        .select_related("student", "student__house")
        .get(pk=exeat.pk)
    )
    if locked.status != Exeat.Status.PENDING:
        raise ValueError("Only pending requests can be approved.")
    if locked.exeat_type == Exeat.ExeatType.EMERGENCY:
        raise ValueError(
            "General emergency passes must use the emergency override workflow."
        )
    try:
        assert_active_term(locked.academic_term)
    except ValidationError as error:
        raise ValueError(
            "This request belongs to a closed term. Reject it and make a new "
            "request in the current term."
        ) from error
    _assert_return_not_passed(locked)
    if guardian_rejected(locked):
        raise ValueError("A guardian rejection blocks ordinary approval.")

    policy = evaluate_exeat_policy(locked)
    locked.policy_evaluation = policy
    if policy["status"] == "blocked":
        raise ValueError(policy["reason"])
    if policy.get("missing_guardian_consent"):
        raise ValueError(
            "Guardian consent is required for this exeat category before ordinary approval."
        )
    missing = missing_sign_offs(locked, actor=actor)
    if missing:
        raise ValueError(missing_sign_offs_message(missing))
    if MEDICAL_SIGN_OFF in missing_sign_offs(locked):
        _confirmation, policy = decide_exeat_confirmation(
            locked,
            confirmation_type=MEDICAL_SIGN_OFF,
            status=ExeatConfirmation.Status.CONFIRMED,
            actor=actor,
            notes="Given with the medical lead's approval.",
        )
    if policy["status"] == "exception_required":
        override_reason = (
            policy_override_reason or locked.policy_override_reason or ""
        ).strip()
        if not override_reason:
            raise ValueError(
                "A restricted-period exception reason is required before approval."
            )
        locked.policy_override_reason = override_reason
        policy = evaluate_exeat_policy(locked)
        locked.policy_evaluation = policy
        if policy["status"] != "allowed_with_override":
            raise ValueError(policy["reason"])

    profile = get_user_profile(actor)
    if profile is None or not profile.can_approve_exeat(locked):
        raise ValueError("This account is not authorized to approve this pass.")
    if profile.must_leave_to_another_approver(locked):
        raise ValueError(OWN_REQUEST_MESSAGE)

    if approved_by is None:
        linked_housemaster = getattr(actor, "housemaster", None)
        if linked_housemaster is not None and (
            linked_housemaster.is_senior_housemaster
            or linked_housemaster.house_id == locked.student.house_id
        ):
            approved_by = linked_housemaster

    locked.approved_by = approved_by
    locked.approved_by_user = actor
    locked.status = Exeat.Status.APPROVED
    if remarks is not None:
        locked.approval_remarks = remarks
    locked.save()
    if locked.policy_override_reason:
        AuditEvent.record(
            actor=actor,
            action=AuditEvent.Action.EXEAT_POLICY_OVERRIDE,
            target_type="Exeat",
            target_id=locked.pk,
            summary=f"Authorized restricted-period exception for {locked.exeat_number}",
            before={"policy_status": policy.get("status")},
            after={
                "policy_status": "allowed_with_override",
                "policy_override_reason": locked.policy_override_reason,
            },
        )
    _movement, movement_created = ExeatMovement.objects.get_or_create(exeat=locked)
    enqueue_exeat_event_sms(locked, SMSDelivery.EventType.APPROVED)
    return locked, movement_created


def other_active_pass(exeat, *, lock=False):
    """Return ``(pass, student_is_out)`` for the student's other active pass.

    A student may hold one active pass. It counts as unused until a departure
    is recorded at the gate or by reconciliation.
    """
    passes = Exeat.objects.filter(
        student_id=exeat.student_id, is_active=True
    ).exclude(pk=exeat.pk)
    if lock:
        # The gate locks the same row, so a departure cannot slip in between.
        passes = passes.select_for_update(of=("self",))
    active = passes.first()
    if active is None:
        return None, False
    student_is_out = (
        ExeatMovement.objects.filter(
            exeat=active, actual_departure__isnull=False
        ).exists()
        or ExeatReconciliation.objects.filter(exeat=active).exists()
    )
    return active, student_is_out


def _replace_unused_pass(exeat, *, actor, reason):
    """Cancel the student's unused pass so an override can proceed (D16)."""
    unused, student_is_out = other_active_pass(exeat, lock=True)
    if unused is None:
        return None
    if student_is_out:
        raise ValueError(
            f"This student is recorded as out on {unused.exeat_number}. Record "
            "their return before approving another pass."
        )
    note = f"Replaced by emergency override {exeat.exeat_number}."
    unused.status = Exeat.Status.CANCELLED
    unused.decision_actor_name_snapshot = _display_name(actor)
    unused.approval_remarks = "\n".join(filter(None, [unused.approval_remarks, note]))
    unused.save()
    # No cancellation message: it tells guardians the student remains on campus.
    AuditEvent.record(
        actor=actor,
        action=AuditEvent.Action.EXEAT_CANCELLED,
        target_type="Exeat",
        target_id=unused.pk,
        summary=f"Cancelled {unused.exeat_number}: replaced by {exeat.exeat_number}",
        before={"status": Exeat.Status.APPROVED},
        after={
            "status": Exeat.Status.CANCELLED,
            "replaced_by": exeat.exeat_number,
            "reason": reason,
        },
    )
    return unused


@transaction.atomic
def approve_with_override(exeat, *, actor, reason):
    """Approve a pending pass through the documented emergency/medical path.

    General emergency overrides are restricted to the Headmaster/ADMIN and
    Senior Housemaster roles.  A Medical/Infirmary Lead may use the path only
    for medical passes.  Every use creates a 24-hour review item.  An unused
    pass the student already holds is cancelled in the same step.
    """
    reason = (reason or "").strip()
    if not reason:
        raise ValueError("An immediate reason is required for an emergency override.")

    locked = (
        Exeat.objects.select_for_update(of=("self",))
        .select_related("student", "student__house", "movement")
        .get(pk=exeat.pk)
    )
    if locked.status != Exeat.Status.PENDING:
        raise ValueError("Only pending requests can be approved through an override.")
    if locked.exeat_type not in (
        Exeat.ExeatType.MEDICAL,
        Exeat.ExeatType.EMERGENCY,
    ):
        raise ValueError(
            "The emergency override is limited to Medical and general Emergency "
            "passes. Use the normal approval workflow for other leave types."
        )
    _assert_return_not_passed(locked)
    profile = get_user_profile(actor)
    is_superuser = bool(actor and getattr(actor, "is_superuser", False))
    if not is_superuser and (profile is None or not profile.can_approve_exeat(locked)):
        raise ValueError("This account is not authorized to approve this pass.")

    if locked.exeat_type == Exeat.ExeatType.MEDICAL:
        review_type = ExeatReview.ReviewType.MEDICAL_AFTER_HOURS
        if not (
            is_superuser
            or (
                profile is not None
                and (
                    profile.is_admin
                    or profile.is_domestic_head
                    or profile.is_senior_housemaster
                    or profile.is_medical
                )
            )
        ):
            raise ValueError(
                "Medical overrides require a Medical/Infirmary Lead, Assistant Headmaster (Domestic), "
                "Senior Housemaster, or administrator."
            )
    else:
        review_type = ExeatReview.ReviewType.EMERGENCY_OVERRIDE
        if not (
            is_superuser
            or (
                profile is not None
                and (
                    profile.is_admin
                    or profile.is_domestic_head
                    or profile.is_senior_housemaster
                )
            )
        ):
            raise ValueError(
                "General emergency overrides require the Headmaster, Assistant Headmaster (Domestic), "
                "or Senior Housemaster. Housemasters may initiate, not authorize."
            )

    replaced = _replace_unused_pass(locked, actor=actor, reason=reason)

    locked.approved_by_user = actor
    if profile.is_housemaster:
        locked.approved_by = getattr(actor, "housemaster", None)
    locked.status = Exeat.Status.APPROVED
    locked.is_emergency_override = True
    locked.approval_remarks = (
        f"{locked.approval_remarks}\nEmergency override: {reason}"
        if locked.approval_remarks
        else f"Emergency override: {reason}"
    )
    if replaced is not None:
        locked.approval_remarks += f"\nReplaced unused pass {replaced.exeat_number}."
    locked.save()
    ExeatMovement.objects.get_or_create(exeat=locked)
    enqueue_exeat_event_sms(locked, SMSDelivery.EventType.APPROVED)

    now = timezone.now()
    review, _ = ExeatReview.objects.get_or_create(
        exeat=locked,
        review_type=review_type,
        defaults={
            "reason": reason,
            "authorized_by": actor,
            "authorized_at": now,
            "due_at": now + timedelta(hours=24),
            "status": ExeatReview.Status.PENDING,
        },
    )
    if review.reason != reason:
        review.reason = reason
        review.authorized_by = actor
        review.authorized_at = now
        review.due_at = now + timedelta(hours=24)
        review.save()

    review_url = reverse("core:exeat_review_decision", args=[review.pk])
    reviewer_roles = {final_approver_role(), StaffRole.DOMESTIC_HEAD}
    if is_headmaster(actor):
        reviewer_roles.add(StaffRole.ADMIN)
    _notify_roles(
        roles=reviewer_roles,
        student=locked.student,
        kind=StaffNotification.Kind.EXEAT_REVIEW,
        title="Emergency exeat review required",
        message=(
            f"{locked.exeat_number} for {locked.student.full_name} was approved "
            f"through an emergency path by {_display_name(actor)}. Review is due "
            "within 24 hours."
        ),
        url=review_url,
    )
    AuditEvent.record(
        actor=actor,
        action=AuditEvent.Action.EMERGENCY_OVERRIDE,
        target_type="Exeat",
        target_id=locked.pk,
        summary=f"Emergency override used for {locked.exeat_number}: {reason}",
        before={
            "guardian_consent": {
                "decision": locked.guardian_decision or None,
                "decided_at": (
                    locked.guardian_decided_at.isoformat()
                    if locked.guardian_decided_at
                    else None
                ),
                "phone": locked.guardian_decision_phone or None,
            }
        },
        after={
            "review_type": review_type,
            "review_id": str(review.pk),
            "due_at": review.due_at.isoformat(),
        },
    )
    return locked, review


def _may_review(user, review):
    """Whether the user's role lets them review this emergency decision."""
    profile = get_user_profile(user)
    return bool(profile and profile.is_domestic_head) or can_give_second_approval(
        user, review.authorized_by
    )


def notify_overdue_reviews(*, now=None):
    """Alert each reviewer once about every emergency review past its deadline.

    The person who authorized the emergency is left out because they cannot
    review their own decision. Returns the number of alerts created.
    """
    from core.permissions import can_access_campus

    now = now or timezone.now()
    title = "Emergency exeat review overdue"
    reviews = list(
        ExeatReview.objects.filter(
            status=ExeatReview.Status.PENDING, due_at__lte=now
        ).select_related("exeat__student__house", "authorized_by__profile")
    )
    if not reviews:
        return 0
    urls = {
        review.pk: reverse("core:exeat_review_decision", args=[review.pk])
        for review in reviews
    }
    told = set(
        StaffNotification.objects.filter(
            kind=StaffNotification.Kind.EXEAT_REVIEW,
            title=title,
            url__in=urls.values(),
        ).values_list("user_id", "url")
    )
    reviewers = [
        profile.user
        for profile in UserProfile.objects.filter(
            role__in=(
                StaffRole.HEADMASTER,
                StaffRole.ADMIN,
                StaffRole.DOMESTIC_HEAD,
            ),
            user__is_active=True,
        ).select_related("user")
    ]
    alerts = []
    for review in reviews:
        student = review.exeat.student
        for user in reviewers:
            if user.pk == review.authorized_by_id or (user.pk, urls[review.pk]) in told:
                continue
            if not _may_review(user, review):
                continue
            if not can_access_campus(
                user,
                student.campus_id,
                fallback_campus_id=student.house.campus_id if student.house_id else None,
            ):
                continue
            alerts.append(
                StaffNotification(
                    user=user,
                    kind=StaffNotification.Kind.EXEAT_REVIEW,
                    title=title,
                    message=(
                        f"The review of {review.exeat.exeat_number} for "
                        f"{student.full_name} was due by "
                        f"{timezone.localtime(review.due_at):%d %b %Y, %H:%M}. "
                        "Record a decision now."
                    ),
                    url=urls[review.pk],
                )
            )
    StaffNotification.objects.bulk_create(alerts)
    return len(alerts)


@transaction.atomic
def decide_exeat_review(review, *, reviewer, outcome, notes=""):
    """Record the post-hoc outcome of an emergency/medical review."""
    if outcome not in ExeatReview.Outcome.values:
        raise ValueError("Choose a valid review outcome.")
    locked = ExeatReview.objects.select_for_update().select_related("exeat").get(
        pk=review.pk
    )
    if locked.status != ExeatReview.Status.PENDING:
        raise ValueError("This review has already been decided.")
    if not _may_review(reviewer, locked):
        raise ValueError(
            "Only the Headmaster or Assistant Headmaster (Domestic) can review this case."
        )
    if locked.authorized_by_id == reviewer.pk and not reviewer.is_superuser:
        raise ValueError("The authorizer cannot complete their own post-hoc review.")

    locked.status = (
        ExeatReview.Status.ESCALATED
        if outcome == ExeatReview.Outcome.ESCALATED
        else ExeatReview.Status.REVIEWED
    )
    locked.outcome = outcome
    locked.reviewed_by = reviewer
    locked.reviewed_at = timezone.now()
    locked.review_notes = (notes or "").strip()
    locked.save()

    if locked.authorized_by_id:
        StaffNotification.objects.create(
            user=locked.authorized_by,
            kind=StaffNotification.Kind.EXEAT_REVIEW,
            title="Exeat review completed",
            message=(
                f"{locked.exeat.exeat_number}: {locked.get_outcome_display()}. "
                f"{locked.review_notes}"
            ).strip(),
            url=reverse("core:exeat_detail", args=[locked.exeat_id]),
        )
    AuditEvent.record(
        actor=reviewer,
        action=AuditEvent.Action.EXEAT_REVIEW_DECIDED,
        target_type="ExeatReview",
        target_id=locked.pk,
        summary=f"{locked.exeat.exeat_number}: {locked.get_outcome_display()}",
        after={"outcome": outcome, "notes": locked.review_notes},
    )
    return locked
