from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from core.models import (
    AcademicPeriod,
    Dormitory,
    Exeat,
    ExeatCategory,
    ExeatMovement,
    ExeatReview,
    House,
    Programme,
    StaffRole,
    Student,
    get_user_profile,
)
from core.services.exeat_workflow import (
    approve_exeat,
    approve_with_override,
    cancel_exeat,
    reschedule_exeat,
)
from core.services.gate_movements import record_gate_departure, record_gate_return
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


@override_settings(
    EXEAT_TIME_ZONE="UTC",
    EXEAT_ALLOWED_START_HOUR=5,
    EXEAT_ALLOWED_END_HOUR=18,
)
class ExeatWindowRecheckLifecycleTests(TestCase):
    def setUp(self):
        self.year, self.term = create_active_calendar()
        house = House.objects.create(name="Window Recheck House")
        dormitory = Dormitory.objects.create(
            house=house,
            name="Window Recheck Dorm",
            gender=Dormitory.GenderBlock.MALE,
        )
        programme = Programme.objects.create(name="Window Recheck Programme")
        self.student = Student.objects.create(
            admission_no="WINDOW-001",
            index_number="WINDOW-IDX-001",
            full_name="Window Recheck Student",
            gender=Student.Gender.MALE,
            programme=programme,
            house=house,
            dormitory=dormitory,
        )

    def _make_actor(self, username):
        actor = get_user_model().objects.create_superuser(
            username=username,
            email=f"{username}@example.com",
            password="test-password-123",
        )
        profile = get_user_profile(actor)
        profile.role = StaffRole.ADMIN
        profile.save(update_fields=["role"])
        return actor

    def _night_datetimes(self):
        zone = ZoneInfo("UTC")
        return (
            datetime(2026, 11, 12, 23, 0, tzinfo=zone),
            datetime(2026, 11, 13, 1, 0, tzinfo=zone),
        )

    @override_settings(EXEAT_ALLOWED_START_HOUR=0, EXEAT_ALLOWED_END_HOUR=24)
    def _create_night_pass(self, *, status=Exeat.Status.PENDING, actor=None):
        departure, returned = self._night_datetimes()
        return Exeat.objects.create(
            student=self.student,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.TOWN,
            reason="Late visit",
            destination="Town",
            expected_departure=departure,
            expected_return=returned,
            status=status,
            approved_by_user=actor,
        )

    def test_existing_pending_pass_can_be_saved_after_school_hours_change(self):
        exeat = self._create_night_pass()

        exeat.destination = "Updated Town"
        exeat.save()

        exeat.refresh_from_db()
        self.assertEqual(exeat.destination, "Updated Town")

    def test_existing_pending_pass_can_be_approved_after_school_hours_change(self):
        exeat = self._create_night_pass()
        actor = self._make_actor("window-approve-actor")

        approved, _movement_created = approve_exeat(exeat, actor=actor)

        self.assertEqual(approved.status, Exeat.Status.APPROVED)
        self.assertEqual(approved.approved_by_user, actor)

    def test_existing_approved_pass_can_be_cancelled_after_school_hours_change(self):
        actor = self._make_actor("window-cancel-actor")
        exeat = self._create_night_pass(status=Exeat.Status.APPROVED, actor=actor)

        cancelled = cancel_exeat(exeat, actor=actor)

        self.assertEqual(cancelled.status, Exeat.Status.CANCELLED)

    def test_existing_approved_pass_can_be_returned_after_school_hours_change(self):
        actor = self._make_actor("window-return-actor")
        with override_settings(EXEAT_ALLOWED_START_HOUR=0, EXEAT_ALLOWED_END_HOUR=24):
            exeat = self._create_night_pass(
                status=Exeat.Status.APPROVED, actor=actor
            )
            departure, _returned = self._night_datetimes()
            record_gate_departure(
                exeat,
                actor=actor,
                recorded_by="Night Officer",
                at=departure,
                reconcile_roll_calls=False,
            )

        movement, recorded = record_gate_return(
            exeat,
            actor=actor,
            recorded_by="Night Officer",
            at=departure + timezone.timedelta(minutes=30),
        )

        self.assertTrue(recorded)
        self.assertEqual(movement.exeat_id, exeat.pk)

    def test_new_pass_creation_still_rejects_outside_current_window(self):
        departure, returned = self._night_datetimes()

        with self.assertRaises(ValidationError) as error:
            Exeat.objects.create(
                student=self.student,
                academic_term=self.term,
                exeat_type=Exeat.ExeatType.TOWN,
                reason="Late visit",
                destination="Town",
                expected_departure=departure,
                expected_return=returned,
                status=Exeat.Status.PENDING,
            )

        self.assertIn("expected_departure", error.exception.message_dict)

    def _create_pending_night_exeat(self, *, exeat_type, category=None):
        departure, returned = self._night_datetimes()
        return Exeat.objects.create(
            student=self.student,
            academic_term=self.term,
            category=category,
            exeat_type=exeat_type,
            reason="Night departure",
            destination="Regional Hospital",
            expected_departure=departure,
            expected_return=returned,
            status=Exeat.Status.PENDING,
        )

    def test_approve_exeat_allows_restricted_category_night_pass(self):
        category = ExeatCategory.objects.create(
            code="night-restricted",
            name="Night Restricted",
            legacy_exeat_type=Exeat.ExeatType.TOWN,
            allows_restricted_override=True,
            is_active=True,
        )
        exeat = self._create_pending_night_exeat(
            exeat_type=Exeat.ExeatType.TOWN,
            category=category,
        )
        actor = self._make_actor("night-restricted-approver")

        approved, movement_created = approve_exeat(exeat, actor=actor)

        self.assertEqual(approved.status, Exeat.Status.APPROVED)
        self.assertTrue(movement_created)
        self.assertTrue(ExeatMovement.objects.filter(exeat=approved).exists())

    def test_approve_with_override_allows_medical_night_pass(self):
        category = ExeatCategory.objects.create(
            code="medical-night",
            name="Medical Night",
            legacy_exeat_type=Exeat.ExeatType.MEDICAL,
            allows_restricted_override=True,
            is_active=True,
        )
        exeat = self._create_pending_night_exeat(
            exeat_type=Exeat.ExeatType.MEDICAL,
            category=category,
        )
        actor = self._make_actor("night-medical-approver")

        approved, review = approve_with_override(
            exeat,
            actor=actor,
            reason="Acute medical emergency after school hours",
        )

        self.assertEqual(approved.status, Exeat.Status.APPROVED)
        self.assertTrue(approved.is_emergency_override)
        self.assertEqual(review.review_type, ExeatReview.ReviewType.MEDICAL_AFTER_HOURS)
        self.assertTrue(ExeatMovement.objects.filter(exeat=approved).exists())

    def test_approve_with_override_allows_emergency_night_pass(self):
        exeat = self._create_pending_night_exeat(
            exeat_type=Exeat.ExeatType.EMERGENCY,
        )
        actor = self._make_actor("night-emergency-approver")

        approved, review = approve_with_override(
            exeat,
            actor=actor,
            reason="Urgent family emergency after school hours",
        )

        self.assertEqual(approved.status, Exeat.Status.APPROVED)
        self.assertTrue(approved.is_emergency_override)
        self.assertEqual(review.review_type, ExeatReview.ReviewType.EMERGENCY_OVERRIDE)
        self.assertTrue(ExeatMovement.objects.filter(exeat=approved).exists())
