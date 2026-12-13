import json

from django.core.cache import cache
from django.test import RequestFactory, TestCase, override_settings

from core.api.tests.factories import create_house, create_school, create_staff
from core.models import (
    AuditEvent,
    Dormitory,
    DormitoryRoom,
    StaffRole,
)
from core.models import APIAccessToken
from core.api.views import housing
from core.api.tests.factories import create_student


@override_settings(TENANCY_ENABLED=False)
class HousingOperationsApiParityTests(TestCase):
    def setUp(self):
        cache.clear()
        create_school()
        self.house = create_house("Placement House")
        self.boys = Dormitory.objects.create(
            house=self.house,
            name="Boys Block",
            gender=Dormitory.GenderBlock.MALE,
            capacity=20,
        )
        self.girls = Dormitory.objects.create(
            house=self.house,
            name="Girls Block",
            gender=Dormitory.GenderBlock.FEMALE,
            capacity=20,
        )
        self.boys_room = DormitoryRoom.objects.create(
            dormitory=self.boys, name="B-1", capacity=4
        )
        self.girls_room = DormitoryRoom.objects.create(
            dormitory=self.girls, name="G-1", capacity=4
        )
        self.admin = create_staff("placement-admin", role=StaffRole.ADMIN)
        self.hm = create_staff(
            "placement-hm", role=StaffRole.HOUSEMASTER, house=self.house
        )
        self.other_house = create_house("Other House")
        self.other_hm = create_staff(
            "placement-other-hm",
            role=StaffRole.HOUSEMASTER,
            house=self.other_house,
        )
        self.factory = RequestFactory()
        self.tokens = {}

    def _request(self, user, view, payload, *args):
        raw_token = self.tokens.get(user.pk)
        if raw_token is None:
            _token, raw_token = APIAccessToken.issue(user)
            self.tokens[user.pk] = raw_token
        request = self.factory.post(
            "/api/v1/test/",
            data=json.dumps(payload),
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {raw_token}",
        )
        return view(request, *args)

    def _body(self, response):
        return json.loads(response.content)

    def test_bulk_assignment_splits_genders_and_allocates_beds_with_audit(self):
        boy = create_student(
            "PLACE-BOY",
            house=self.house,
            dormitory=self.boys,
            gender="male",
        )
        girl = create_student(
            "PLACE-GIRL",
            house=self.house,
            dormitory=self.girls,
            gender="female",
        )

        response = self._request(
            self.hm,
            housing.bulk_room_assignment,
            {
                "student_ids": [str(boy.pk), str(girl.pk)],
                "male_room_id": str(self.boys_room.pk),
                "female_room_id": str(self.girls_room.pk),
                "auto_allocate_beds": True,
            },
            self.house.pk,
        )

        self.assertEqual(response.status_code, 200, response.content)
        data = self._body(response)["data"]
        self.assertEqual(data["assigned_count"], 2)
        self.assertEqual(data["allocated_bed_count"], 2)
        boy.refresh_from_db()
        girl.refresh_from_db()
        self.assertEqual(boy.room, self.boys_room)
        self.assertEqual(girl.room, self.girls_room)
        self.assertIsNotNone(boy.bed_number)
        self.assertIsNotNone(girl.bed_number)
        self.assertEqual(
            AuditEvent.objects.filter(target_type="StudentPlacement").count(), 4
        )

    def test_bulk_assignment_rejects_cross_house_targets(self):
        student = create_student(
            "PLACE-SCOPE",
            house=self.house,
            dormitory=self.boys,
            gender="male",
        )
        response = self._request(
            self.other_hm,
            housing.bulk_room_assignment,
            {
                "student_ids": [str(student.pk)],
                "room_id": str(self.boys_room.pk),
            },
            self.house.pk,
        )

        self.assertEqual(response.status_code, 404, response.content)
        student.refresh_from_db()
        self.assertIsNone(student.room_id)

    def test_auto_placement_plan_is_dry_run_and_execute_audits_changes(self):
        student = create_student(
            "PLACE-AUTO",
            house=self.house,
            dormitory=self.boys,
            gender="male",
        )
        payload = {"scope": "unplaced", "auto_allocate_beds": True}

        preview = self._request(
            self.hm,
            housing.auto_placement_plan,
            payload,
            self.house.pk,
        )

        self.assertEqual(preview.status_code, 200, preview.content)
        self.assertFalse(self._body(preview)["data"]["executed"])
        self.assertEqual(
            self._body(preview)["data"]["plan"]["total_room_assignments"], 1
        )
        student.refresh_from_db()
        self.assertIsNone(student.room_id)

        executed = self._request(
            self.hm,
            housing.auto_placement_execute,
            payload,
            self.house.pk,
        )

        self.assertEqual(executed.status_code, 200, executed.content)
        self.assertTrue(self._body(executed)["data"]["executed"])
        student.refresh_from_db()
        self.assertEqual(student.room, self.boys_room)
        self.assertIsNotNone(student.bed_number)
        self.assertTrue(
            AuditEvent.objects.filter(
                target_type="StudentPlacement",
                target_id=str(student.pk),
            ).exists()
        )

    def test_dual_bed_allocation_requires_two_distinct_students(self):
        upper = create_student(
            "PLACE-UPPER",
            house=self.house,
            dormitory=self.boys,
            room=self.boys_room,
        )
        lower = create_student(
            "PLACE-LOWER",
            house=self.house,
            dormitory=self.boys,
            room=self.boys_room,
        )

        invalid = self._request(
            self.hm,
            housing.room_bed_allocation,
            {
                "mode": "dual",
                "bunk_number": 1,
                "upper_student_id": str(upper.pk),
                "lower_student_id": str(upper.pk),
            },
            self.house.pk,
            self.boys_room.pk,
        )
        self.assertEqual(invalid.status_code, 400, invalid.content)

        valid = self._request(
            self.hm,
            housing.room_bed_allocation,
            {
                "mode": "dual",
                "bunk_number": 1,
                "upper_student_id": str(upper.pk),
                "lower_student_id": str(lower.pk),
            },
            self.house.pk,
            self.boys_room.pk,
        )
        self.assertEqual(valid.status_code, 200, valid.content)
        upper.refresh_from_db()
        lower.refresh_from_db()
        self.assertEqual((upper.bed_number, lower.bed_number), (1, 2))
