from django.core.cache import cache
from django.test import TestCase

from core.api.tests.factories import (
    auth,
    create_house,
    create_school,
    create_staff,
    create_student,
    login,
    token_from,
)
from core.models import Dormitory, DormitoryRoom, StaffRole


class HousingOverviewApiTests(TestCase):
    def setUp(self):
        cache.clear()
        create_school()
        self.house = create_house("North House")
        self.dormitory = Dormitory.objects.create(
            house=self.house,
            name="North Block",
            gender=Dormitory.GenderBlock.MALE,
            capacity=10,
        )
        self.room = DormitoryRoom.objects.create(
            dormitory=self.dormitory,
            name="N-1",
            capacity=5,
        )
        create_student(
            "HOUSING-001",
            house=self.house,
            dormitory=self.dormitory,
            room=self.room,
        )
        create_student(
            "HOUSING-002",
            house=self.house,
            dormitory=self.dormitory,
            room=self.room,
        )
        create_staff("housing-admin", role=StaffRole.ADMIN)
        create_staff(
            "housing-hm",
            role=StaffRole.HOUSEMASTER,
            house=self.house,
        )
        create_staff("housing-senior", role=StaffRole.SENIOR_HOUSEMASTER)

    def test_admin_can_read_capacity_and_occupancy_rollups(self):
        token = token_from(login(self.client, "housing-admin"))
        response = self.client.get(
            "/api/v1/houses/occupancy/",
            **auth(token),
        )

        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()["data"]
        house = next(row for row in data["houses"] if row["name"] == "North House")
        dormitory = house["dormitories"][0]
        room = dormitory["rooms"][0]
        self.assertEqual(data["summary"]["total_boarders"], 2)
        self.assertEqual(data["summary"]["capacity"], 10)
        self.assertEqual(data["summary"]["occupancy_rate"], 20.0)
        self.assertEqual(house["boarders"], 2)
        self.assertEqual(dormitory["boarders"], 2)
        self.assertEqual(room["boarders"], 2)
        self.assertEqual(room["remaining_capacity"], 3)

    def test_housemaster_cannot_read_school_wide_occupancy(self):
        token = token_from(login(self.client, "housing-hm"))
        response = self.client.get(
            "/api/v1/houses/occupancy/",
            **auth(token),
        )

        self.assertEqual(response.status_code, 403)

    def test_senior_housemaster_can_read_occupancy(self):
        token = token_from(login(self.client, "housing-senior"))
        response = self.client.get(
            "/api/v1/houses/occupancy/",
            **auth(token),
        )

        self.assertEqual(response.status_code, 200, response.content)
