from datetime import datetime
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from core.models import (
    AcademicPeriod,
    Dormitory,
    Exeat,
    ExeatCategory,
    House,
    Programme,
    Student,
)
from core.services.exeat_workflow import reschedule_exeat
from core.testing import create_active_calendar


class ExeatLifecycleValidationTests(SimpleTestCase):
    def make_exeat(self, *, status, residency, adding):
        student = Student(
            pk=1,
            status=status,
            residency=residency,
        )
        exeat = Exeat(
            student=student,
            expected_departure=timezone.make_aware(datetime(2026, 11, 12, 8)),
            expected_return=timezone.make_aware(datetime(2026, 11, 12, 9)),
            is_emergency_override=True,
        )
        exeat.pk = None if adding else 1
        exeat._state.adding = adding
        return exeat

    def test_existing_pass_can_be_saved_after_student_becomes_completed(self):
        exeat = self.make_exeat(
            status=Student.EnrollmentStatus.COMPLETED,
            residency=Student.ResidencyStatus.BOARDING,
            adding=False,
        )

        exeat.clean()

    def test_existing_pass_can_be_saved_after_student_becomes_day_student(self):
        exeat = self.make_exeat(
            status=Student.EnrollmentStatus.ENROLLED,
            residency=Student.ResidencyStatus.DAY,
            adding=False,
        )

        exeat.clean()

    @patch("tenancy.entitlements.feature_enabled", return_value=True)
    @patch("core.services.calendar_guard.resolve_operational_term")
    def test_new_pass_still_rejects_completed_students(
        self, resolve_operational_term, feature_enabled
    ):
        exeat = self.make_exeat(
            status=Student.EnrollmentStatus.COMPLETED,
            residency=Student.ResidencyStatus.BOARDING,
            adding=True,
        )

        with self.assertRaises(ValidationError):
            exeat.clean()

        resolve_operational_term.assert_called_once()
        feature_enabled.assert_called_once_with("exeat_gate")

    @patch("tenancy.entitlements.feature_enabled", return_value=True)
    @patch("core.services.calendar_guard.resolve_operational_term")
    def test_new_pass_still_rejects_day_students(
        self, resolve_operational_term, feature_enabled
    ):
        exeat = self.make_exeat(
            status=Student.EnrollmentStatus.ENROLLED,
            residency=Student.ResidencyStatus.DAY,
            adding=True,
        )

        with self.assertRaises(ValidationError):
            exeat.clean()

        resolve_operational_term.assert_called_once()
        feature_enabled.assert_called_once_with("exeat_gate")


class ExeatLifecyclePersistenceTests(TestCase):
    def setUp(self):
        self.year, self.term = create_active_calendar()
        house = House.objects.create(name="Lifecycle Test House")
        dormitory = Dormitory.objects.create(
            house=house,
            name="Lifecycle Test Dorm",
            gender=Dormitory.GenderBlock.MALE,
        )
        programme = Programme.objects.create(name="Lifecycle Test Programme")
        self.student = Student.objects.create(
            admission_no="LIFECYCLE-001",
            index_number="LIFECYCLE-IDX-001",
            full_name="Lifecycle Test Student",
            gender=Student.Gender.MALE,
            programme=programme,
            house=house,
            dormitory=dormitory,
        )
        AcademicPeriod.objects.create(
            academic_year=self.year,
            academic_term=self.term,
            name="Term 1",
            period_type=AcademicPeriod.PeriodType.TERM,
            start_date=self.term.start_date,
            end_date=self.term.end_date,
        )
        category, _ = ExeatCategory.objects.get_or_create(
            code="medical",
            defaults={
                "name": "Medical",
                "legacy_exeat_type": "Medical",
                "allows_restricted_override": True,
                "required_confirmation_roles": ["medical"],
                "maximum_duration_hours": 72,
                "guardian_consent_required": True,
                "is_active": True,
            },
        )
        self.exeat = Exeat.objects.create(
            student=self.student,
            academic_term=self.term,
            category=category,
            exeat_type=Exeat.ExeatType.MEDICAL,
            reason="Medical appointment",
            destination="Regional Hospital",
            expected_departure=timezone.make_aware(datetime(2026, 11, 12, 8)),
            expected_return=timezone.make_aware(datetime(2026, 11, 12, 9)),
            status=Exeat.Status.PENDING,
        )

    def test_existing_pass_can_be_cancelled_after_student_status_changes(self):
        Student.objects.filter(pk=self.student.pk).update(
            status=Student.EnrollmentStatus.COMPLETED,
            residency=Student.ResidencyStatus.DAY,
        )
        self.exeat.refresh_from_db()

        self.exeat.status = Exeat.Status.CANCELLED
        self.exeat.save()

        self.exeat.refresh_from_db()
        self.assertEqual(self.exeat.status, Exeat.Status.CANCELLED)

    @override_settings(EXEAT_ALLOWED_START_HOUR=5, EXEAT_ALLOWED_END_HOUR=18)
    def test_rescheduling_still_rejects_times_outside_the_allowed_window(self):
        self.exeat.category.allows_restricted_override = False
        self.exeat.category.save(update_fields=["allows_restricted_override", "updated_at"])
        departure = timezone.make_aware(datetime(2026, 11, 12, 3))
        returned = timezone.make_aware(datetime(2026, 11, 12, 4))

        with self.assertRaisesMessage(ValueError, "must be scheduled"):
            reschedule_exeat(
                self.exeat,
                new_departure=departure,
                new_return=returned,
                reason="Test invalid schedule",
                actor=None,
            )

    @override_settings(EXEAT_ALLOWED_START_HOUR=5, EXEAT_ALLOWED_END_HOUR=18)
    def test_rescheduling_pending_restricted_category_allows_night_window(self):
        departure = timezone.make_aware(datetime(2026, 11, 12, 22))
        returned = timezone.make_aware(datetime(2026, 11, 12, 23))

        change = reschedule_exeat(
            self.exeat,
            new_departure=departure,
            new_return=returned,
            reason="Approved restricted-category schedule",
            actor=None,
        )

        self.assertEqual(change.new_departure, departure)
        self.assertEqual(change.new_return, returned)
        self.exeat.refresh_from_db()
        self.assertEqual(self.exeat.expected_departure, departure)
        self.assertEqual(self.exeat.expected_return, returned)
