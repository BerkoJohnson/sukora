"""Exeat decisions must fail politely when a model rule rejects them.

Regression under test: quick-reject saved the pass with no error handling at all
and cancel only caught ``ValueError``, so a model-level ``ValidationError`` —
here the calendar guard that fires once a term has closed or the academic year
is no longer current — escaped as an unhandled 500 in front of the Housemaster
pressing the button.
"""

from datetime import date

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import (
    AcademicTerm,
    AcademicYear,
    AuditEvent,
    Dormitory,
    Exeat,
    Guardian,
    House,
    HouseMaster,
    Programme,
    Student,
)
from core.services.exeat_workflow import approve_with_override

User = get_user_model()


class ExeatDecisionValidationTests(TestCase):
    def setUp(self):
        self.year = AcademicYear.objects.create(
            start_date=date(2026, 9, 1),
            end_date=date(2027, 8, 31),
            is_current=True,
        )
        self.term = AcademicTerm.objects.create(
            academic_year=self.year,
            term=AcademicTerm.TermChoice.TERM_1,
            level=AcademicTerm.LevelChoice.ALL,
            start_date=date(2026, 9, 1),
            end_date=date(2026, 12, 15),
            is_current=True,
        )
        self.house = House.objects.create(name="Volta House")
        self.dormitory = Dormitory.objects.create(
            house=self.house,
            name="Volta Block A",
            gender=Dormitory.GenderBlock.MALE,
            capacity=60,
        )
        self.programme = Programme.objects.create(name="General Arts", code="GA")
        self.guardian = Guardian.objects.create(
            full_name="Mrs Osei", phone_number="0244000111"
        )
        self.student = Student.objects.create(
            admission_no="SHS-2026-LOCK-1",
            index_number="IDX-2026-LOCK-1",
            full_name="Kwabena Osei",
            gender=Student.Gender.MALE,
            date_of_birth=date(2009, 1, 1),
            programme=self.programme,
            residency=Student.ResidencyStatus.BOARDING,
            house=self.house,
            dormitory=self.dormitory,
            guardian=self.guardian,
        )
        self.housemaster = HouseMaster.objects.create(
            full_name="Mr Yeboah",
            staff_id="HM-LOCK-1",
            phone_number="0244000222",
            house=self.house,
        )
        self.user = User.objects.create_superuser(
            username="lock-superuser", email="lock@example.com", password="password123"
        )
        self.client.force_login(self.user)

    def make_exeat(self, status):
        exeat = Exeat.objects.create(
            student=self.student,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=timezone.now() - timezone.timedelta(hours=5),
            expected_return=timezone.now() - timezone.timedelta(hours=1),
            destination="Town",
            reason="Weekend leave",
            status=Exeat.Status.PENDING,
        )
        if status != Exeat.Status.PENDING:
            exeat.status = status
            exeat.approved_by = self.housemaster
            exeat.approved_by_user = self.user
            exeat.save()
        return exeat

    def close_the_school_year(self):
        """Simulate the operational lock without touching the pass itself."""
        AcademicTerm.objects.update(is_current=False)
        AcademicYear.objects.update(is_current=False)

    def error_messages(self, response):
        return [str(message) for message in response.context["messages"]]

    def assert_calendar_locked_error(self, response):
        messages = self.error_messages(response)
        self.assertTrue(
            any(
                "inactive or closed academic term" in message for message in messages
            ),
            messages,
        )

    def test_reject_still_works_when_the_year_is_closed(self):
        exeat = self.make_exeat(Exeat.Status.PENDING)
        self.close_the_school_year()

        response = self.client.post(
            reverse("core:exeat_action", args=[exeat.pk, "reject"]),
            {"approval_remarks": "Return date clashes with the exam timetable."},
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        exeat.refresh_from_db()
        self.assertEqual(exeat.status, Exeat.Status.REJECTED)
        self.assertTrue(
            AuditEvent.objects.filter(
                action=AuditEvent.Action.EXEAT_REJECTED, target_id=str(exeat.pk)
            ).exists()
        )

    def test_approve_is_refused_with_a_message_when_the_year_is_closed(self):
        exeat = self.make_exeat(Exeat.Status.PENDING)
        self.close_the_school_year()

        response = self.client.post(
            reverse("core:exeat_action", args=[exeat.pk, "approve"]), follow=True
        )

        self.assertEqual(response.status_code, 200)
        exeat.refresh_from_db()
        self.assertEqual(exeat.status, Exeat.Status.PENDING)
        messages = self.error_messages(response)
        self.assertTrue(
            any("belongs to a closed term" in message for message in messages),
            messages,
        )

    def test_emergency_override_still_works_when_the_year_is_closed(self):
        exeat = self.make_exeat(Exeat.Status.PENDING)
        Exeat.objects.filter(pk=exeat.pk).update(
            exeat_type=Exeat.ExeatType.EMERGENCY,
            expected_return=timezone.now() + timezone.timedelta(hours=2),
        )
        self.close_the_school_year()

        approved, _review = approve_with_override(
            exeat, actor=self.user, reason="Family emergency"
        )

        self.assertEqual(approved.status, Exeat.Status.APPROVED)

    def test_cancel_reports_a_message_instead_of_500_when_the_year_is_closed(self):
        exeat = self.make_exeat(Exeat.Status.APPROVED)
        self.close_the_school_year()

        response = self.client.post(
            reverse("core:exeat_action", args=[exeat.pk, "cancel"]),
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        exeat.refresh_from_db()
        self.assertEqual(exeat.status, Exeat.Status.APPROVED)
        self.assert_calendar_locked_error(response)
