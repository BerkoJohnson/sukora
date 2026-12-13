from datetime import timedelta

from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from core.api.tests.factories import (
    auth,
    create_house,
    create_school,
    create_staff,
    create_student,
    login,
    token_from,
)
from core.models import Exeat, StaffRole


class GlobalSearchApiTests(TestCase):
    def setUp(self):
        cache.clear()
        create_school()
        self.house_a = create_house("Search House A")
        self.house_b = create_house("Search House B")
        self.student_a = create_student(
            "SEARCH-001",
            full_name="Unique Search Student",
            house=self.house_a,
        )
        self.student_b = create_student(
            "SEARCH-002",
            full_name="Unique Search Student B",
            house=self.house_b,
        )
        self.admin = create_staff("search-admin", role=StaffRole.ADMIN)
        create_staff("search-hm-a", role=StaffRole.HOUSEMASTER, house=self.house_a)
        create_staff("search-hm-b", role=StaffRole.HOUSEMASTER, house=self.house_b)

    def _exeat(self, student, admission_reason):
        now = timezone.now()
        return Exeat.objects.create(
            student=student,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now + timedelta(hours=1),
            expected_return=now + timedelta(hours=3),
            destination="Search destination",
            reason=admission_reason,
        )

    def test_short_query_returns_empty_results(self):
        token = token_from(login(self.client, "search-admin"))
        response = self.client.get("/api/v1/search/?q=s", **auth(token))

        self.assertEqual(response.status_code, 200)
        data = response.json()["data"]
        self.assertTrue(data["is_short"])
        self.assertEqual(data["total_results"], 0)

    def test_results_respect_house_scope(self):
        self._exeat(self.student_a, "Unique Search Reason")
        self._exeat(self.student_b, "Unique Search Reason")
        token = token_from(login(self.client, "search-hm-a"))

        response = self.client.get(
            "/api/v1/search/?q=Unique%20Search",
            **auth(token),
        )

        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()["data"]
        self.assertEqual(
            [row["id"] for row in data["students"]],
            [str(self.student_a.pk)],
        )
        self.assertEqual(len(data["exeats"]), 1)
        self.assertEqual(data["exeats"][0]["student"]["id"], str(self.student_a.pk))
