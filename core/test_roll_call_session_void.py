"""Roll-call sessions are withdrawn, never destroyed.

Regression under test: ``roll_call_delete_session_view`` called ``session.delete()``,
which cascaded to every ``RollCallEntry`` and left no audit trail — destroying
attendance evidence that ``DECISIONS.md`` D1 says must be retained until a written
retention schedule exists. Voiding keeps the rows, records who withdrew the muster,
and hides it from the working lists and reports.
"""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import (
    AcademicTerm,
    AcademicYear,
    AuditEvent,
    Dormitory,
    House,
    HouseMaster,
    Programme,
    RollCallAbsenceFollowUp,
    RollCallEntry,
    RollCallSession,
    StaffRole,
    Student,
    get_user_profile,
)
from core.services.reports import get_detailed_report
from core.services.roll_call import (
    complete_roll_call_session,
    create_roll_call_session,
    resolve_absence_follow_up,
    update_entry_status,
)

User = get_user_model()

VOIDED = "Voided"


class RollCallVoidFixture:
    """Shared school structure plus one housemaster-owned evening muster."""

    def setUp(self):
        self.year = AcademicYear.objects.create(
            start_date=timezone.now().date(),
            end_date=timezone.now().date() + timezone.timedelta(days=300),
            is_current=True,
        )
        self.term = AcademicTerm.objects.create(
            academic_year=self.year,
            term=AcademicTerm.TermChoice.TERM_1,
            level=AcademicTerm.LevelChoice.ALL,
            start_date=timezone.now().date(),
            end_date=timezone.now().date() + timezone.timedelta(days=90),
            is_current=True,
        )
        self.house = House.objects.create(name="Volta House")
        self.dormitory = Dormitory.objects.create(
            house=self.house,
            name="Volta Block A",
            gender=Dormitory.GenderBlock.MALE,
            capacity=60,
        )
        self.programme = Programme.objects.create(name="Business", code="BUS")
        self.boarders = [
            self.make_student(f"VOID-{position}", f"Boarder {position}")
            for position in (1, 2)
        ]
        self.user = User.objects.create_user(username="hm_volta", password="password123")
        self.housemaster = HouseMaster.objects.create(
            user=self.user,
            full_name="Master Volta",
            staff_id="STF-VLT-01",
            phone_number="0241999888",
            house=self.house,
        )
        profile = get_user_profile(self.user)
        profile.role = StaffRole.HOUSEMASTER
        profile.save(update_fields=["role"])
        profile.roll_call_dormitories.add(self.dormitory)

    def make_student(self, admission_no, name):
        return Student.objects.create(
            admission_no=admission_no,
            index_number=f"IDX-{admission_no}",
            full_name=name,
            gender=Student.Gender.MALE,
            date_of_birth=timezone.now().date() - timezone.timedelta(days=365 * 16),
            programme=self.programme,
            residency=Student.ResidencyStatus.BOARDING,
            house=self.house,
            dormitory=self.dormitory,
        )

    def make_session(self, **overrides):
        kwargs = {
            "house": self.house,
            "dormitory": self.dormitory,
            "session_type": RollCallSession.SessionType.EVENING,
            "conducted_by": self.housemaster,
            "created_by": self.user,
        }
        kwargs.update(overrides)
        return create_roll_call_session(**kwargs)

    def void(self, session):
        self.client.force_login(self.user)
        return self.client.post(
            reverse("core:roll_call_delete", args=[session.pk]),
            follow=True,
        )


class RollCallSessionVoidTests(RollCallVoidFixture, TestCase):
    def test_void_action_is_shown_only_for_active_unexpired_roll_calls(self):
        session = self.make_session()
        self.client.force_login(self.user)
        url = reverse("core:roll_call_sessions")
        query = {"session_id": str(session.pk)}

        active_response = self.client.get(url, query)
        self.assertContains(active_response, "Void Roll Call")

        RollCallSession.objects.filter(pk=session.pk).update(
            status=RollCallSession.Status.COMPLETED
        )
        completed_response = self.client.get(url, query)
        self.assertNotContains(completed_response, "Void Roll Call")

        RollCallSession.objects.filter(pk=session.pk).update(
            status=RollCallSession.Status.EXPIRED
        )
        expired_response = self.client.get(url, query)
        self.assertNotContains(expired_response, "Void Roll Call")

    def test_voiding_keeps_the_session_and_its_attendance_records(self):
        session = self.make_session()
        update_entry_status(
            session.entries.first(),
            RollCallEntry.Status.ABSENT,
            updated_by=self.user,
        )
        entry_pks = list(session.entries.values_list("pk", flat=True))

        self.void(session)

        self.assertTrue(RollCallSession.objects.filter(pk=session.pk).exists())
        self.assertEqual(
            list(session.entries.values_list("pk", flat=True)), entry_pks
        )
        session.refresh_from_db()
        self.assertEqual(session.status, VOIDED)
        self.assertEqual(
            session.entries.filter(status=RollCallEntry.Status.ABSENT).count(), 1
        )

    def test_voiding_records_an_audit_event(self):
        session = self.make_session()

        self.void(session)

        event = AuditEvent.objects.get(
            action="roll_call_session_voided",
            target_type="RollCallSession",
            target_id=str(session.pk),
        )
        self.assertEqual(event.actor, self.user)
        self.assertIn(self.house.name, event.summary)

    def test_voided_session_is_hidden_from_the_roll_call_list(self):
        session = self.make_session()
        self.void(session)
        kept_session = self.make_session(session_type="Morning")

        response = self.client.get(reverse("core:roll_call_sessions"))
        listed = [row.pk for row in response.context["recent_sessions"]]

        self.assertEqual(response.status_code, 200)
        self.assertNotIn(session.pk, listed)
        self.assertIn(kept_session.pk, listed)

    def test_voiding_an_in_progress_session_frees_the_slot_for_a_new_muster(self):
        session = self.make_session()

        self.void(session)
        replacement = self.make_session()

        self.assertNotEqual(replacement.pk, session.pk)
        self.assertEqual(replacement.status, RollCallSession.Status.IN_PROGRESS)
        self.assertEqual(
            RollCallSession.objects.filter(pk=session.pk, status=VOIDED).count(), 1
        )

    def test_marks_are_rejected_on_a_voided_session(self):
        session = self.make_session()
        self.void(session)
        session.refresh_from_db()

        with self.assertRaisesMessage(
            ValueError, "This roll call session was voided and can no longer change."
        ):
            update_entry_status(
                session.entries.first(),
                RollCallEntry.Status.PRESENT,
                updated_by=self.user,
            )

    def test_a_voided_session_cannot_be_finalized(self):
        session = self.make_session()
        for entry in session.entries.all():
            update_entry_status(
                entry, RollCallEntry.Status.PRESENT, updated_by=self.user
            )
        self.void(session)
        session.refresh_from_db()

        with self.assertRaisesRegex(ValueError, "voided"):
            complete_roll_call_session(session)
        session.refresh_from_db()
        self.assertEqual(session.status, VOIDED)

    def test_a_voided_sessions_absence_follow_up_cannot_be_resolved(self):
        session = self.make_session()
        update_entry_status(
            session.entries.first(),
            RollCallEntry.Status.ABSENT,
            updated_by=self.user,
        )
        follow_up = session.entries.first().absence_follow_ups.get()
        self.void(session)

        with self.assertRaisesRegex(ValueError, "voided"):
            resolve_absence_follow_up(
                follow_up,
                RollCallAbsenceFollowUp.Status.EXCUSED,
                self.user,
                "Parent confirmed the student was in the clinic.",
                RollCallEntry.Status.INFIRMARY,
            )
        follow_up.entry.refresh_from_db()
        self.assertEqual(follow_up.entry.status, RollCallEntry.Status.ABSENT)

    def test_a_voided_sessions_follow_up_is_out_of_the_pending_panel(self):
        session = self.make_session()
        update_entry_status(
            session.entries.first(),
            RollCallEntry.Status.ABSENT,
            updated_by=self.user,
        )
        self.void(session)

        response = self.client.get(reverse("core:roll_call_sessions"))

        self.assertEqual(response.context["pending_follow_up_count"], 0)

    def test_voided_session_is_excluded_from_the_attendance_report(self):
        from core.services.reports import get_detailed_report

        voided = self.make_session()
        retained = self.make_session(session_type="Morning")
        self.void(voided)

        report = get_detailed_report("attendance")

        self.assertEqual(len(report["rows"]), 1)


class RollCallVoidAccessTests(RollCallVoidFixture, TestCase):
    def test_staff_outside_the_ownership_rule_still_get_a_missing_session(self):
        session = self.make_session()
        intruder = User.objects.create_user(username="hm_other", password="password123")
        intruder_house = House.objects.create(name="Anany House")
        HouseMaster.objects.create(
            user=intruder,
            full_name="Master Anany",
            staff_id="STF-ANY-01",
            phone_number="0241999444",
            house=intruder_house,
        )
        profile = get_user_profile(intruder)
        profile.role = StaffRole.HOUSEMASTER
        profile.save(update_fields=["role"])

        self.client.force_login(intruder)
        response = self.client.post(reverse("core:roll_call_delete", args=[session.pk]))

        self.assertEqual(response.status_code, 404)
        session.refresh_from_db()
        self.assertEqual(session.status, RollCallSession.Status.IN_PROGRESS)
        self.assertFalse(
            AuditEvent.objects.filter(action="roll_call_session_voided").exists()
        )
