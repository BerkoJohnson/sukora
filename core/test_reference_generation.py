"""Generated institutional references must stay unique when a candidate collides.

Both ``Exeat.exeat_number`` and ``DisputeCase.reference`` are ``unique=True`` and
were derived from the first 8 hex characters of the row UUID, so a collision
surfaced as a raw database error instead of a regenerated reference.
"""

from datetime import timedelta
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from core.models import (
    AcademicTerm,
    AcademicYear,
    ClassGroup,
    DisputeCase,
    Dormitory,
    Exeat,
    House,
    Programme,
    Student,
)


class ReferenceCollisionTests(TestCase):
    def setUp(self):
        today = timezone.now().date()
        self.year = AcademicYear.objects.create(
            name="2025/2026",
            start_date=today,
            end_date=today + timedelta(days=365),
            is_current=True,
        )
        AcademicTerm.objects.create(
            academic_year=self.year,
            term=AcademicTerm.TermChoice.TERM_1,
            level=AcademicTerm.LevelChoice.ALL,
            start_date=today,
            end_date=today + timedelta(days=90),
            is_current=True,
        )
        self.house = House.objects.create(name="Aggrey House")
        self.dorm = Dormitory.objects.create(
            name="Block A",
            house=self.house,
            capacity=50,
            gender=Dormitory.GenderBlock.MALE,
        )
        programme = Programme.objects.create(name="General Science")
        ClassGroup.objects.create(name="3S1", programme=programme)
        self.student = Student.objects.create(
            full_name="Kwame Mensah",
            admission_no="ADM-9001",
            index_number="1009001",
            gender=Student.Gender.MALE,
            house=self.house,
            dormitory=self.dorm,
            programme=programme,
        )

    def _make_exeat(self):
        now = timezone.now()
        return Exeat.objects.create(
            student=self.student,
            reason="Home visit",
            destination="Kumasi",
            expected_departure=now + timedelta(hours=1),
            expected_return=now + timedelta(hours=4),
        )

    def _make_dispute(self):
        return DisputeCase.objects.create(
            student=self.student,
            category=DisputeCase.Category.OTHER,
            details="Guardian disputes the recorded return time.",
        )

    def test_exeat_number_is_regenerated_when_candidate_is_taken(self):
        with patch(
            "core.models._reference_token", side_effect=["DUPLICATE", "DUPLICATE", "FRESH"]
        ):
            first = self._make_exeat()
            second = self._make_exeat()

        self.assertTrue(first.exeat_number.endswith("DUPLICATE"))
        self.assertTrue(second.exeat_number.endswith("FRESH"))

    def test_dispute_reference_is_regenerated_when_candidate_is_taken(self):
        with patch(
            "core.models._reference_token", side_effect=["DUPLICATE", "DUPLICATE", "FRESH"]
        ):
            first = self._make_dispute()
            second = self._make_dispute()

        self.assertTrue(first.reference.endswith("DUPLICATE"))
        self.assertTrue(second.reference.endswith("FRESH"))

    def test_exhausted_candidates_raise_validation_error_not_database_error(self):
        first = self._make_exeat()
        taken = first.exeat_number.split("-")[-1]

        with patch("core.models._reference_token", return_value=taken):
            with self.assertRaises(ValidationError):
                self._make_exeat()

    def test_batch_of_generated_references_is_unique(self):
        numbers = [self._make_exeat().exeat_number for _ in range(50)]
        self.assertEqual(len(numbers), len(set(numbers)))
