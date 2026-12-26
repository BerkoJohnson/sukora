"""Roll call, registers and conduct records match what staff saw and who acted."""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import (
    ClassAttendanceRecord,
    ClassGroup,
    DisciplinaryRecord,
    Exeat,
    ExeatMovement,
    ExeatReconciliation,
    RollCallAbsenceFollowUp,
    RollCallEntry,
    RollCallSession,
    SickBayVisit,
    StaffRole,
    get_user_profile,
)
from core.services.roll_call import (
    complete_roll_call_session,
    create_roll_call_session,
    mark_all_present,
    resolve_absence_follow_up,
    update_entry_status,
)
from core.services.teaching_learning import (
    get_class_attendance_sheet,
    get_student_live_exceptions,
    record_daily_class_attendance,
)
from core.test_audit_batch1 import _create_school_fixtures

Entry = RollCallEntry.Status
FollowUp = RollCallAbsenceFollowUp.Status


def make_pass(f, *, status=Exeat.Status.APPROVED, departs=-60, returns=120):
    """A pass whose times are minutes from now."""
    now = timezone.now()
    return Exeat.objects.create(
        student=f.boarder_one,
        academic_term=f.term,
        exeat_type=Exeat.ExeatType.TOWN,
        expected_departure=now + timezone.timedelta(minutes=departs),
        expected_return=now + timezone.timedelta(minutes=returns),
        destination="Town",
        reason="Family visit",
        status=status,
        approved_by=f.housemaster if status == Exeat.Status.APPROVED else None,
    )


def make_movement(exeat, *, left=-60, returned=None):
    now = timezone.now()
    return ExeatMovement.objects.create(
        exeat=exeat,
        actual_departure=now + timezone.timedelta(minutes=left),
        actual_return=(
            None if returned is None else now + timezone.timedelta(minutes=returned)
        ),
    )


class RollCallFaultTests(TestCase):
    def setUp(self):
        self.f = _create_school_fixtures()
        self.session = create_roll_call_session(
            house=self.f.house,
            conducted_by=self.f.housemaster,
            created_by=self.f.hm_user,
            dormitory=self.f.dormitory,
        )
        self.entry = self.session.entries.get(student=self.f.boarder_one)
        self.other = self.session.entries.get(student=self.f.boarder_two)

    def mark(self, entry, status):
        return update_entry_status(entry, status, updated_by=self.f.hm_user)

    def finish_with_an_absence(self):
        self.mark(self.entry, Entry.ABSENT)
        self.mark(self.other, Entry.PRESENT)
        complete_roll_call_session(self.session)
        return self.entry.absence_follow_ups.get()

    def expire_with_an_absence(self):
        self.mark(self.entry, Entry.ABSENT)
        RollCallSession.objects.filter(pk=self.session.pk).update(
            created_at=timezone.now() - timezone.timedelta(hours=3)
        )
        return self.entry.absence_follow_ups.get()

    def confirm(self, follow_up, user=None):
        return resolve_absence_follow_up(
            follow_up,
            FollowUp.CONFIRMED,
            user or self.f.hm_user,
            "Nobody has seen the student.",
        )

    # A real absence can still be confirmed once roll call is closed.

    def check_confirmed(self, follow_up):
        record = self.confirm(follow_up)
        follow_up.refresh_from_db()
        self.entry.refresh_from_db()
        self.assertEqual(follow_up.status, FollowUp.CONFIRMED)
        self.assertEqual(self.entry.status, Entry.ABSENT)
        self.assertEqual(record.roll_call_entry, self.entry)

    def test_an_absence_can_be_confirmed_after_roll_call_is_finished(self):
        self.check_confirmed(self.finish_with_an_absence())

    def test_an_absence_can_be_confirmed_after_roll_call_expires(self):
        self.check_confirmed(self.expire_with_an_absence())

    def test_a_closed_mark_still_needs_a_correction(self):
        follow_up = self.finish_with_an_absence()
        for resolution, status in (
            (FollowUp.CORRECTED, Entry.PRESENT),
            (FollowUp.EXCUSED, Entry.OFFICIAL_ACTIVITY),
        ):
            with self.assertRaisesMessage(ValueError, "Request a correction"):
                resolve_absence_follow_up(
                    follow_up, resolution, self.f.hm_user, "Changed.", status
                )
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.status, Entry.ABSENT)

    def test_the_closed_page_offers_only_to_confirm_the_absence(self):
        follow_up = self.finish_with_an_absence()
        self.client.force_login(self.f.hm_user)
        page = self.client.get(
            reverse("core:roll_call_sessions"), {"session_id": self.session.pk}
        )
        self.assertContains(page, "Confirm absence")
        self.assertContains(page, "Request correction")
        self.assertNotContains(page, "Verified status")

        saved = self.client.post(
            reverse("core:roll_call_resolve_absence_follow_up", args=[follow_up.pk]),
            {"resolution": "Confirmed", "resolution_note": "Not on campus."},
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(saved.status_code, 200)
        self.assertNotContains(saved, "Confirm absence")
        follow_up.refresh_from_db()
        self.assertEqual(follow_up.status, FollowUp.CONFIRMED)

    def test_the_open_page_still_offers_every_review_answer(self):
        self.mark(self.entry, Entry.ABSENT)
        self.client.force_login(self.f.hm_user)
        page = self.client.get(
            reverse("core:roll_call_sessions"), {"session_id": self.session.pk}
        )
        for answer in ("Confirm unexcused", "Authorized reason", "Recording error"):
            self.assertContains(page, answer)

    def test_a_confirmed_absence_names_whoever_confirmed_it(self):
        follow_up = self.finish_with_an_absence()
        head = get_user_model().objects.create_user(
            "fault-head", password="test-password", first_name="Efua", last_name="Sarpong"
        )
        record = self.confirm(follow_up, user=head)
        self.assertEqual(record.logged_by_user, head)
        self.assertEqual(record.logged_by_display, "Efua Sarpong")

    # "Mark Eligible Present" leaves absences alone.

    def test_bulk_present_leaves_absences_alone(self):
        self.mark(self.entry, Entry.ABSENT)
        self.assertEqual(mark_all_present(self.session), 1)
        self.entry.refresh_from_db()
        self.other.refresh_from_db()
        self.assertEqual(self.entry.status, Entry.ABSENT)
        self.assertEqual(self.entry.absence_follow_ups.get().status, FollowUp.PENDING)
        self.assertEqual(self.other.status, Entry.PRESENT)

    # "On Exeat" needs a pass that covers the student now.

    def test_on_exeat_is_refused_without_a_pass_for_now(self):
        cases = {
            "no pass": lambda: None,
            "rejected": lambda: make_pass(self.f, status=Exeat.Status.REJECTED),
            "pending": lambda: make_pass(self.f, status=Exeat.Status.PENDING),
            "not yet due to leave": lambda: make_pass(self.f, departs=60),
            "pass has ended": lambda: make_pass(self.f, departs=-120, returns=-30),
            "already returned": lambda: make_movement(
                make_pass(self.f), left=-50, returned=-10
            ),
            "never used": lambda: ExeatReconciliation.objects.create(
                exeat=make_pass(self.f),
                outcome=ExeatReconciliation.Outcome.UNUSED,
                reason="Stayed on campus.",
            ),
        }
        for name, build in cases.items():
            with self.subTest(name):
                Exeat.objects.all().delete()
                build()
                with self.assertRaisesMessage(ValueError, "no approved exeat"):
                    self.mark(self.entry, Entry.ON_EXEAT)
                self.entry.refresh_from_db()
                self.assertEqual(self.entry.status, Entry.UNMARKED)

    def test_on_exeat_is_accepted_with_a_pass_for_now(self):
        cases = {
            "approved, not scanned at the gate": lambda: make_pass(self.f),
            "out and late": lambda: make_movement(
                make_pass(self.f, departs=-120, returns=-30), left=-110
            ),
        }
        for name, build in cases.items():
            with self.subTest(name):
                Exeat.objects.all().delete()
                self.mark(self.entry, Entry.UNMARKED)
                build()
                self.mark(self.entry, Entry.ON_EXEAT)
                self.entry.refresh_from_db()
                self.assertEqual(self.entry.status, Entry.ON_EXEAT)

    def test_an_absence_review_cannot_excuse_a_student_without_a_pass(self):
        self.mark(self.entry, Entry.ABSENT)
        follow_up = self.entry.absence_follow_ups.get()
        answer = (follow_up, FollowUp.EXCUSED, self.f.hm_user, "On a pass.", Entry.ON_EXEAT)
        with self.assertRaisesMessage(ValueError, "no approved exeat"):
            resolve_absence_follow_up(*answer)
        make_pass(self.f)
        resolve_absence_follow_up(*answer)
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.status, Entry.ON_EXEAT)


class RegisterLockTests(TestCase):
    def setUp(self):
        self.f = _create_school_fixtures()
        self.student = self.f.boarder_one
        self.class_group = ClassGroup.objects.create(
            name="2 Science A", programme=self.f.programme, grade_number=2
        )
        type(self.student).objects.filter(pk=self.student.pk).update(
            class_group=self.class_group
        )

    def locked(self, day=None):
        found = get_student_live_exceptions([self.student.pk], target_date=day)
        return {name for name, ids in found.items() if self.student.pk in ids}

    def test_a_student_is_locked_only_while_out(self):
        movement = make_movement(make_pass(self.f))
        self.assertEqual(self.locked(), {"exeat_ids"})
        movement.actual_return = timezone.now()
        movement.save()
        self.assertEqual(self.locked(), set())

    def test_an_unused_pass_does_not_lock_a_student(self):
        make_pass(self.f)
        self.assertEqual(self.locked(), set())

    def test_a_pass_settled_by_hand_locks_only_while_out(self):
        now = timezone.now()
        settled = ExeatReconciliation.objects.create(
            exeat=make_pass(self.f),
            outcome=ExeatReconciliation.Outcome.STUDENT_OUT,
            actual_departure=now - timezone.timedelta(minutes=50),
            reason="Gate was closed.",
        )
        self.assertEqual(self.locked(), {"exeat_ids"})
        ExeatReconciliation.objects.filter(pk=settled.pk).update(actual_return=now)
        self.assertEqual(self.locked(), set())

    def test_a_student_is_locked_only_while_in_the_sick_bay(self):
        visit = SickBayVisit.objects.create(
            student=self.student, checked_in_by=self.f.hm_user
        )
        self.assertEqual(self.locked(), {"infirmary_ids"})
        SickBayVisit.objects.filter(pk=visit.pk).update(checked_out_at=timezone.now())
        self.assertEqual(self.locked(), set())

    def test_an_earlier_day_still_shows_who_was_out_that_day(self):
        day = 24 * 60
        make_movement(
            make_pass(self.f, departs=-3 * day, returns=-day),
            left=-3 * day,
            returned=-day,
        )
        two_days_ago = timezone.localdate() - timezone.timedelta(days=2)
        self.assertEqual(self.locked(two_days_ago), {"exeat_ids"})
        self.assertEqual(self.locked(), set())

    def test_a_returned_student_can_be_marked_in_the_class_register(self):
        make_movement(make_pass(self.f), left=-50, returned=-5)
        record_daily_class_attendance(
            academic_year=self.f.year,
            class_group=self.class_group,
            status_by_student_id={self.student.pk: ClassAttendanceRecord.Status.LATE},
        )
        sheet = get_class_attendance_sheet(self.f.year, self.class_group)
        (row,) = sheet["rows"]
        self.assertEqual(row["status"], ClassAttendanceRecord.Status.LATE)
        self.assertFalse(row["has_exception"])


class ConductRecorderTests(TestCase):
    def test_a_conduct_record_names_staff_who_are_not_house_staff(self):
        f = _create_school_fixtures()
        user = get_user_model().objects.create_user(
            "fault-admin", password="test-password", first_name="Yaw", last_name="Darko"
        )
        profile = get_user_profile(user)
        profile.role = StaffRole.ADMIN
        profile.save(update_fields=["role"])
        self.client.force_login(user)
        self.client.post(
            reverse("core:incident_create"),
            {
                "student": f.boarder_one.pk,
                "offense": "Noise after lights out",
                "severity": DisciplinaryRecord.Severity.MINOR,
                "action_taken": "Warning",
                "description": "",
            },
        )
        record = DisciplinaryRecord.objects.get()
        self.assertEqual(record.logged_by_user, user)
        self.assertEqual(record.logged_by_role_snapshot, StaffRole.ADMIN)
        self.assertContains(self.client.get(reverse("core:conduct_list")), "Yaw Darko")
