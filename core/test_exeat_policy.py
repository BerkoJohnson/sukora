from datetime import date, datetime

from django.test import TestCase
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
from core.services.exeat_policy import evaluate_exeat_policy
from core.testing import create_active_calendar


class ExeatAcademicPeriodPolicyTests(TestCase):
    def setUp(self):
        self.year, self.term = create_active_calendar(
            start_date=date(2026, 9, 18),
            end_date=date(2026, 12, 15),
        )
        self.house = House.objects.create(name="Policy Test House")
        self.dormitory = Dormitory.objects.create(
            house=self.house,
            name="Policy Test Dorm",
            gender=Dormitory.GenderBlock.MALE,
        )
        programme = Programme.objects.create(name="Policy Test Programme")
        self.student = Student.objects.create(
            admission_no="POLICY-001",
            index_number="POLICY-IDX-001",
            full_name="Policy Test Student",
            gender=Student.Gender.MALE,
            programme=programme,
            house=self.house,
            dormitory=self.dormitory,
        )
        self.category, _ = ExeatCategory.objects.get_or_create(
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
        AcademicPeriod.objects.create(
            academic_year=self.year,
            academic_term=self.term,
            name="Term 1",
            period_type=AcademicPeriod.PeriodType.TERM,
            start_date=self.term.start_date,
            end_date=self.term.end_date,
        )
        self.exeat = Exeat.objects.create(
            student=self.student,
            academic_term=self.term,
            category=self.category,
            exeat_type=Exeat.ExeatType.MEDICAL,
            reason="Medical appointment",
            destination="Regional Hospital",
            expected_departure=timezone.make_aware(datetime(2026, 11, 8, 5)),
            expected_return=timezone.make_aware(datetime(2026, 11, 9, 17)),
            status=Exeat.Status.PENDING,
        )

    def test_regular_term_does_not_require_a_restricted_period_exception(self):
        policy = evaluate_exeat_policy(self.exeat)

        self.assertEqual(policy["status"], "allowed")
        self.assertTrue(policy["allowed"])
        self.assertEqual(policy["conflicts"], [])

    def test_explicit_restricted_period_still_requires_an_exception(self):
        AcademicPeriod.objects.create(
            academic_year=self.year,
            academic_term=self.term,
            name="Final examinations",
            period_type=AcademicPeriod.PeriodType.EXAMINATION,
            start_date=date(2026, 11, 8),
            end_date=date(2026, 11, 9),
        )

        policy = evaluate_exeat_policy(self.exeat)

        self.assertEqual(policy["status"], "exception_required")
        self.assertFalse(policy["allowed"])
        self.assertEqual(
            [period["name"] for period in policy["conflicts"]],
            ["Final examinations"],
        )
        self.assertEqual(policy["missing_confirmations"], ["medical"])
